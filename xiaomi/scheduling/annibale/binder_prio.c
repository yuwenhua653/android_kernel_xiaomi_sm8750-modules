// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale Binder priority diagnostics and optional fair-class fallback.
 * The Binder core still applies node minima, privilege checks and restoration.
 */
#include <linux/cred.h>
#include <linux/module.h>
#include <linux/sched.h>
#include <linux/sched/prio.h>
#include <trace/hooks/binder.h>
#include "binder_internal.h"

#define ANDROID_SYSTEM		1000
#define ANDROID_GRAPHICS	1003
#define ANDROID_CAMERASERVER	1047

static unsigned int prio_debug;
static int fallback_nice;
static bool binder_ready;
static bool binder_hooked;
static atomic64_t submitted, oneway, allocated, applied, eligible, adjusted;

static void count_submission(void *data, struct binder_proc *dest,
			     struct binder_proc *src, struct binder_thread *thread,
			     struct binder_transaction_data *tr)
{
	if (tr && READ_ONCE(prio_debug)) {
		atomic64_inc(&submitted);
		if (tr->flags & TF_ONE_WAY)
			atomic64_inc(&oneway);
	}
}

static void count_allocation(void *data, struct binder_transaction *txn)
{
	if (txn && READ_ONCE(prio_debug))
		atomic64_inc(&allocated);
}

static void count_priority(void *data, struct binder_transaction *txn,
			   struct task_struct *worker)
{
	if (txn && worker && READ_ONCE(prio_debug))
		atomic64_inc(&applied);
}

static bool trusted_service(struct task_struct *task)
{
	const char *name;
	bool match;

	switch (__kuid_val(task_uid(task))) {
	case ANDROID_GRAPHICS:
		name = "surfaceflinger";
		break;
	case ANDROID_CAMERASERVER:
		name = "cameraserver";
		break;
	default:
		return false;
	}
	/* Already under Binder locks. Never block acquiring the comm lock. */
	if (!spin_trylock(&task->alloc_lock))
		return false;
	match = !strncmp(task->comm, name, TASK_COMM_LEN);
	spin_unlock(&task->alloc_lock);
	return match;
}

static void route_priority(void *data, struct task_struct *caller,
			   struct task_struct *dest, struct task_struct *worker,
			   int node_id, struct binder_transaction *txn,
			   bool pending_async)
{
	struct binder_node *node;
	int nice = READ_ONCE(fallback_nice);
	u32 uid;

	if (!txn || !dest || caller != current || pending_async ||
	    (txn->flags & TF_ONE_WAY) || !txn->buffer || txn->set_priority_called)
		return;
	if ((txn->priority.sched_policy != SCHED_FIFO &&
	     txn->priority.sched_policy != SCHED_RR) ||
	    txn->priority.prio < 0 || txn->priority.prio >= MAX_RT_PRIO)
		return;
	node = txn->buffer->target_node;
	if (!node || node->debug_id != node_id || node->inherit_rt)
		return;
	uid = __kuid_val(current_uid());
	if (uid != ANDROID_SYSTEM && uid != ANDROID_GRAPHICS && uid != ANDROID_CAMERASERVER)
		return;
	if (!trusted_service(dest))
		return;
	if (READ_ONCE(prio_debug))
		atomic64_inc(&eligible);

	/* Only replace the normal nice 0 fallback for a non-inheriting node. */
	if (nice < 0 && nice >= -4) {
		txn->priority.prio = NICE_TO_PRIO(nice);
		txn->priority.sched_policy = SCHED_NORMAL;
		atomic64_inc(&adjusted);
	}
}

static int bind_hooks(void)
{
	int ret;

	ret = register_trace_android_vh_binder_trans(count_submission, NULL);
	if (ret)
		return ret;
	ret = register_trace_android_vh_binder_transaction_init(count_allocation, NULL);
	if (ret)
		goto undo_submit;
	ret = register_trace_android_vh_binder_set_priority(count_priority, NULL);
	if (ret)
		goto undo_init;
	ret = register_trace_android_vh_binder_proc_transaction(route_priority, NULL);
	if (!ret) {
		binder_hooked = true;
		return 0;
	}
	unregister_trace_android_vh_binder_set_priority(count_priority, NULL);
undo_init:
	unregister_trace_android_vh_binder_transaction_init(count_allocation, NULL);
undo_submit:
	unregister_trace_android_vh_binder_trans(count_submission, NULL);
	tracepoint_synchronize_unregister();
	return ret;
}

static void unbind_hooks(void)
{
	if (!binder_hooked)
		return;
	unregister_trace_android_vh_binder_proc_transaction(route_priority, NULL);
	unregister_trace_android_vh_binder_set_priority(count_priority, NULL);
	unregister_trace_android_vh_binder_transaction_init(count_allocation, NULL);
	unregister_trace_android_vh_binder_trans(count_submission, NULL);
	tracepoint_synchronize_unregister();
	binder_hooked = false;
}

static int set_binder_control(const char *val, const struct kernel_param *kp)
{
	int value, ret = kstrtoint(val, 10, &value);

	if (ret)
		return ret;
	if (kp->arg == &prio_debug ? (value < 0 || value > 1) : (value < -4 || value > 0))
		return -ERANGE;
	if (value && binder_ready && !binder_hooked) {
		ret = bind_hooks();
		if (ret)
			return ret;
	}
	if (kp->arg == &prio_debug)
		WRITE_ONCE(prio_debug, value);
	else
		WRITE_ONCE(fallback_nice, value);
	if (!prio_debug && !fallback_nice)
		unbind_hooks();
	return 0;
}

static int get_binder_counts(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf,
			  "submitted=%lld oneway=%lld allocated=%lld applied=%lld eligible=%lld adjusted=%lld\n",
			  atomic64_read(&submitted), atomic64_read(&oneway),
			  atomic64_read(&allocated), atomic64_read(&applied),
			  atomic64_read(&eligible), atomic64_read(&adjusted));
}

static const struct kernel_param_ops binder_counts_ops = { .get = get_binder_counts };
static const struct kernel_param_ops debug_ops = {
	.set = set_binder_control,
	.get = param_get_uint,
};
static const struct kernel_param_ops nice_ops = {
	.set = set_binder_control,
	.get = param_get_int,
};
module_param_cb(prio_debug, &debug_ops, &prio_debug, 0600);
__MODULE_PARM_TYPE(prio_debug, "uint");
module_param_cb(fallback_nice, &nice_ops, &fallback_nice, 0600);
__MODULE_PARM_TYPE(fallback_nice, "int");
module_param_cb(counts, &binder_counts_ops, NULL, 0400);
MODULE_PARM_DESC(prio_debug, "Collect aggregate transaction counts, 0 or 1");
MODULE_PARM_DESC(fallback_nice, "Opt-in non-RT Binder fallback, -4..-1, disabled at 0");

static int __init binder_prio_init(void)
{
	int ret = 0;

	kernel_param_lock(THIS_MODULE);
	if (prio_debug || fallback_nice)
		ret = bind_hooks();
	binder_ready = !ret;
	kernel_param_unlock(THIS_MODULE);
	return ret;
}

static void __exit binder_prio_exit(void)
{
	kernel_param_lock(THIS_MODULE);
	binder_ready = false;
	unbind_hooks();
	kernel_param_unlock(THIS_MODULE);
}

module_init(binder_prio_init);
module_exit(binder_prio_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale Binder transaction priority diagnostics");
