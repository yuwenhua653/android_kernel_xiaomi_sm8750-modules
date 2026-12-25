// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) Xiaomi Technologies Co., Ltd. 2020. All rights reserved.
 * Millet Binder hooks, adapted from MiCode dijun-v-oss for Android 6.6.144.
 */
#include <linux/module.h>
#include <linux/overflow.h>
#include <linux/sched/task.h>
#include <trace/hooks/binder.h>
#include "binder_oem.h"
#include "binder_internal.h"

static struct hlist_head *binder_procs;
static struct mutex *binder_procs_lock;
static DEFINE_MUTEX(hook_lock);
static struct oem_binder_hook callbacks;
static struct oem_binder_hook __rcu *hooks;

/* The callback table may be stack allocated. Drain users before replacing
 * it or releasing the consumer module. NULL detaches the current consumer.
 */
void oem_register_binder_hook(struct oem_binder_hook *set)
{
	mutex_lock(&hook_lock);
	if (rcu_access_pointer(hooks)) {
		RCU_INIT_POINTER(hooks, NULL);
		synchronize_rcu();
	}
	if (set) {
		callbacks = *set;
		rcu_assign_pointer(hooks, &callbacks);
	} else {
		memset(&callbacks, 0, sizeof(callbacks));
	}
	mutex_unlock(&hook_lock);
}
EXPORT_SYMBOL_GPL(oem_register_binder_hook);

/* The caller holds a live Binder transaction reference to the destination
 * process. Never take binder_procs_lock (a mutex) inside a tracepoint.
 */
int reset_isfrozen(int uid, int pid, int found, struct binder_proc *proc)
{
	int ret = 0;

	if (!proc || uid < 0 || pid != proc->pid || !READ_ONCE(freezebinder_enable))
		return 0;
	spin_lock(&proc->inner_lock);
	if (!proc->is_dead && proc->tsk) {
		if (!proc->is_frozen) {
			ret = 2;
		} else if (found && !proc->outstanding_txns) {
			unsigned long flags;

			/* Keep the Binder lock order and skip active freeze waiters. */
			spin_lock_irqsave(&proc->freeze_wait.lock, flags);
			if (!waitqueue_active(&proc->freeze_wait)) {
				proc->is_frozen = false;
				ret = 1;
			}
			spin_unlock_irqrestore(&proc->freeze_wait.lock, flags);
		}
	}
	spin_unlock(&proc->inner_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(reset_isfrozen);

static bool pending_txn(struct binder_transaction *txn, struct binder_thread *thread,
			bool sync_only)
{
	bool pending;

	spin_lock(&txn->lock);
	pending = txn->to_thread == thread && (!sync_only || txn->need_reply);
	spin_unlock(&txn->lock);
	return pending;
}

static bool pending_work(struct list_head *head, struct binder_thread *thread,
			 bool sync_only)
{
	struct binder_work *work;

	if (!sync_only)
		return !list_empty(head);
	list_for_each_entry(work, head, entry) {
		struct binder_transaction *txn;

		if (work->type != BINDER_WORK_TRANSACTION)
			continue;
		txn = container_of(work, struct binder_transaction, work);
		if (pending_txn(txn, thread, true))
			return true;
	}
	return false;
}

static bool binder_busy_locked(struct binder_proc *proc)
{
	bool sync_only = READ_ONCE(millet_binder_switch);
	struct rb_node *node;

	lockdep_assert_held(&proc->inner_lock);
	if (pending_work(&proc->todo, NULL, sync_only))
		return true;
	for (node = rb_first(&proc->threads); node; node = rb_next(node)) {
		struct binder_thread *th = rb_entry(node, struct binder_thread, rb_node);

		if (!th->task || th->is_dead)
			continue;
		if (pending_work(&th->todo, th, sync_only) ||
		    (th->transaction_stack && pending_txn(th->transaction_stack, th, sync_only)))
			return true;
	}
	return false;
}

void query_binder_app_stat(int uid)
{
	/* Pairs with publication of binder_procs in mi_binder_preset(). */
	struct mutex *lock = smp_load_acquire(&binder_procs_lock);
	struct oem_binder_hook *set;
	struct binder_proc *proc;
	bool busy = false;

	if (uid < 0 || !lock)
		return;
	mutex_lock(lock);
	hlist_for_each_entry(proc, READ_ONCE(binder_procs), proc_node) {
		if (!proc->tsk || __kuid_val(task_uid(proc->tsk)) != uid)
			continue;
		spin_lock(&proc->inner_lock);
		busy = !proc->is_dead && binder_busy_locked(proc);
		spin_unlock(&proc->inner_lock);
		if (busy)
			break;
	}
	mutex_unlock(lock);
	rcu_read_lock();
	set = rcu_dereference(hooks);
	if (set && set->oem_query_st_hook)
		set->oem_query_st_hook(uid, current, 0, task_pid_nr(current),
				       busy ? BINDER_IN_BUSY : BINDER_IN_IDLE);
	rcu_read_unlock();
}
EXPORT_SYMBOL_GPL(query_binder_app_stat);

static void mi_binder_preset(void *unused, struct hlist_head *head, struct mutex *lock,
			     struct binder_proc *proc)
{
	/* Binder passes the same two static driver objects on every open. */
	if (head && lock) {
		WRITE_ONCE(binder_procs, head);
		/* A non-NULL lock tells queries that the list is valid. */
		smp_store_release(&binder_procs_lock, lock);
	}
}

static void mi_binder_alloc_new_buf_locked(void *unused, size_t size, size_t *space,
					   int is_async, bool *should_fail)
{
	struct oem_binder_hook *set;
	struct binder_alloc *alloc;
	struct binder_proc *proc;
	size_t needed, cutoff;

	if (!is_async || !space)
		return;
	rcu_read_lock();
	set = rcu_dereference(hooks);
	if (!set || !set->oem_buf_overflow_hook)
		goto out;
	cutoff = READ_ONCE(binder_warn_ahead_space);
	if (!cutoff)
		cutoff = set->oem_wahead_space;
	if (!check_add_overflow(size, sizeof(struct binder_buffer), &needed) &&
	    !check_mul_overflow(needed, set->oem_wahead_thresh, &needed) &&
	    *space >= needed && *space >= cutoff)
		goto out;
	alloc = container_of(space, struct binder_alloc, free_async_space);
	proc = container_of(alloc, struct binder_proc, alloc);
	if (proc->tsk)
		set->oem_buf_overflow_hook(proc->tsk, current, task_pid_nr(current), false, 0);
out:
	rcu_read_unlock();
}

static void mi_binder_reply(void *unused, struct binder_proc *target, struct binder_proc *proc,
			    struct binder_thread *thread, struct binder_transaction_data *tr)
{
	struct oem_binder_hook *set;

	rcu_read_lock();
	set = rcu_dereference(hooks);
	if (set && set->oem_reply_hook && target && target->tsk && proc->tsk)
		set->oem_reply_hook(target->tsk, proc->tsk, thread->pid,
				    tr->flags & TF_ONE_WAY, tr->code);
	rcu_read_unlock();
}

/* android_vh_binder_trans runs before security_binder_transaction(). Only
 * dispatch requests after Binder accepted the credentials. Replies have
 * no target_node and are reported by the separate reply hook.
 */
static void mi_binder_transaction(void *unused, struct binder_transaction_data *tr,
				  struct binder_transaction *txn, struct binder_proc *target)
{
	struct oem_binder_hook *set;

	if (!target || !target->tsk || !txn->buffer || !txn->buffer->target_node)
		return;
	rcu_read_lock();
	set = rcu_dereference(hooks);
	if (set && set->oem_trans_hook)
		set->oem_trans_hook(target->tsk, current->group_leader, txn->from_tid,
				    tr->flags & TF_ONE_WAY, tr->code, target);
	rcu_read_unlock();
}

static void mi_binder_wait_for_work(void *unused, bool do_proc_work,
				    struct binder_thread *thread, struct binder_proc *proc)
{
	struct binder_transaction *txn = thread->transaction_stack;
	struct task_struct *dst = NULL;
	struct oem_binder_hook *set;
	bool oneway;
	int code;

	lockdep_assert_held(&proc->inner_lock);
	if (!txn || thread->is_dead || !proc->tsk)
		return;
	rcu_read_lock();
	set = rcu_dereference(hooks);
	if (!set || !set->oem_wait4_hook)
		goto out;
	spin_lock(&txn->lock);
	if (txn->to_proc && txn->to_proc->tsk) {
		dst = get_task_struct(txn->to_proc->tsk);
		oneway = txn->flags & TF_ONE_WAY;
		code = txn->code;
	}
	spin_unlock(&txn->lock);
	if (dst) {
		set->oem_wait4_hook(dst, proc->tsk, thread->pid, oneway, code);
		put_task_struct(dst);
	}
out:
	rcu_read_unlock();
}

static int __init init_binder_gki(void)
{
	int ret;

	ret = register_trace_android_vh_binder_preset(mi_binder_preset, NULL);
	if (ret)
		return ret;
	ret = register_trace_android_vh_binder_reply(mi_binder_reply, NULL);
	if (ret)
		goto err_preset;
	ret = register_trace_android_vh_alloc_oem_binder_struct(mi_binder_transaction, NULL);
	if (ret)
		goto err_reply;
	ret = register_trace_android_vh_binder_wait_for_work(mi_binder_wait_for_work, NULL);
	if (ret)
		goto err_trans;
	ret = register_trace_android_vh_binder_alloc_new_buf_locked(mi_binder_alloc_new_buf_locked,
								    NULL);
	if (!ret)
		return 0;
	unregister_trace_android_vh_binder_wait_for_work(mi_binder_wait_for_work, NULL);
err_trans:
	unregister_trace_android_vh_alloc_oem_binder_struct(mi_binder_transaction, NULL);
err_reply:
	unregister_trace_android_vh_binder_reply(mi_binder_reply, NULL);
err_preset:
	unregister_trace_android_vh_binder_preset(mi_binder_preset, NULL);
	tracepoint_synchronize_unregister();
	return ret;
}

static void __exit exit_binder_gki(void)
{
	unregister_trace_android_vh_binder_alloc_new_buf_locked(mi_binder_alloc_new_buf_locked, NULL);
	unregister_trace_android_vh_binder_wait_for_work(mi_binder_wait_for_work, NULL);
	unregister_trace_android_vh_alloc_oem_binder_struct(mi_binder_transaction, NULL);
	unregister_trace_android_vh_binder_reply(mi_binder_reply, NULL);
	unregister_trace_android_vh_binder_preset(mi_binder_preset, NULL);
	tracepoint_synchronize_unregister();
	oem_register_binder_hook(NULL);
}

module_init(init_binder_gki);
module_exit(exit_binder_gki);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet Android Binder trace integration");
