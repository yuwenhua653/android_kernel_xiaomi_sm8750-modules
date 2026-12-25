// SPDX-License-Identifier: GPL-2.0-only
/* Synchronous Binder QoS propagation using lifecycle events, no vendor storage. */
#include <linux/sched/signal.h>
#include <trace/hooks/binder.h>
#include "os4.h"
#include "control.h"
#include "inheritance.h"

struct qi_request {
	u32 value;
	pid_t pid;
};

static ATOMIC_NOTIFIER_HEAD(qi_events);
static struct os4_transfers transfers;
static DEFINE_RAW_SPINLOCK(transfer_lock);
static bool binder_inherit;
static void apply_inherit(bool enable)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&transfer_lock, flags);
	WRITE_ONCE(binder_inherit, enable);
	if (!enable)
		memset(&transfers, 0, sizeof(transfers));
	raw_spin_unlock_irqrestore(&transfer_lock, flags);
}

static int set_inherit(const char *value, const struct kernel_param *kp)
{
	bool enable;
	int ret = kstrtobool(value, &enable);

	if (!ret)
		apply_inherit(enable);
	return ret;
}

static const struct kernel_param_ops inherit_ops = {
	.set = set_inherit, .get = param_get_bool,
};
module_param_cb(binder_inherit, &inherit_ops, &binder_inherit, 0600);

int register_qievent_notifier(struct notifier_block *nb)
{
	return atomic_notifier_chain_register(&qi_events, nb);
}
EXPORT_SYMBOL_GPL(register_qievent_notifier);

int unregister_qievent_notifier(struct notifier_block *nb)
{
	return atomic_notifier_chain_unregister(&qi_events, nb);
}
EXPORT_SYMBOL_GPL(unregister_qievent_notifier);

u32 get_static_qos_lvl(struct task_struct *p)
{
	return os4_read(p, QOS_BASE);
}
EXPORT_SYMBOL_GPL(get_static_qos_lvl);

int get_proc_static_qos_lvl(struct task_struct *p)
{
	int level;

	if (!p)
		return -EINVAL;
	rcu_read_lock();
	level = get_static_qos_lvl(READ_ONCE(p->group_leader));
	rcu_read_unlock();
	return level;
}
EXPORT_SYMBOL_GPL(get_proc_static_qos_lvl);

u32 get_qos_lvl(struct task_struct *p)
{
	unsigned long flags;
	u32 inherited;
	u32 base = get_static_qos_lvl(p);

	if (!p || !READ_ONCE(binder_inherit))
		return base;
	raw_spin_lock_irqsave(&transfer_lock, flags);
	inherited = os4_inherited(&transfers, (unsigned long)p, p->start_boottime);
	raw_spin_unlock_irqrestore(&transfer_lock, flags);
	return max(base, inherited);
}
EXPORT_SYMBOL_GPL(get_qos_lvl);

bool is_qos_task(struct task_struct *p)
{
	return get_qos_lvl(p) > 5;
}
EXPORT_SYMBOL_GPL(is_qos_task);

u32 get_task_qos_lvl(struct task_struct *p)
{
	return os4_tier(get_qos_lvl(p));
}
EXPORT_SYMBOL_GPL(get_task_qos_lvl);

int kern_qi_set_qos(struct task_struct *p, u32 qos)
{
	int level = os4_decode_qos(qos);
	int ret;

	if (!p || level < 0)
		return -EINVAL;
	ret = os4_set(p, QOS_BASE, level);
	if (!ret)
		atomic_notifier_call_chain(&qi_events, level, p);
	return ret;
}
EXPORT_SYMBOL_GPL(kern_qi_set_qos);

static int set_qos(void __user *arg)
{
	struct qi_request input;
	struct task_struct *p;
	int ret;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	p = os4_get_task(input.pid);
	if (!p)
		return -ESRCH;
	ret = kern_qi_set_qos(p, input.value);
	put_task_struct(p);
	return ret;
}

static int read_qos(void __user *arg, bool process)
{
	struct qi_request input;
	struct task_struct *p, *member;
	int ret = 0;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	rcu_read_lock();
	p = find_task_by_vpid(input.pid);
	if (!p || input.pid <= 0) {
		ret = -ESRCH;
	} else if (process && !thread_group_leader(p)) {
		ret = -EINVAL;
	} else {
		input.value = get_qos_lvl(p);
		if (process)
			for_each_thread(p, member)
				input.value = max(input.value, get_qos_lvl(member));
	}
	rcu_read_unlock();
	if (!ret && copy_to_user(arg, &input, sizeof(input)))
		ret = -EFAULT;
	return ret;
}

static int query_process(void __user *arg)
{
	return read_qos(arg, true);
}

static int query_thread(void __user *arg)
{
	return read_qos(arg, false);
}

static const struct os4_command qi_commands[] = {
	{ _IOW('x', 7, struct qi_request), set_qos },
	{ _IOWR('x', 8, struct qi_request), query_process },
	{ _IOWR('x', 9, struct qi_request), query_thread },
};

/* The finish hook runs on the sender before the destination is woken. */
static void sent(void *unused, struct binder_proc *proc, struct binder_transaction *txn,
		 struct task_struct *target, bool pending_async, bool sync)
{
	unsigned long flags;
	u32 level;

	if (!sync || pending_async || !READ_ONCE(binder_inherit))
		return;
	level = get_qos_lvl(current);
	if (is_vip_task(current))
		level = max(level, 6U);
	if (level <= 5)
		return;
	raw_spin_lock_irqsave(&transfer_lock, flags);
	if (binder_inherit)
		os4_queue_transfer(&transfers, (unsigned long)txn, level);
	raw_spin_unlock_irqrestore(&transfer_lock, flags);
}

static void received(void *unused, struct binder_transaction *txn, struct binder_proc *proc,
		     struct binder_thread *thread, u32 cmd)
{
	unsigned long flags;

	if (!READ_ONCE(binder_inherit))
		return;
	raw_spin_lock_irqsave(&transfer_lock, flags);
	os4_receive(&transfers, (unsigned long)txn, (unsigned long)current,
		    current->start_boottime);
	raw_spin_unlock_irqrestore(&transfer_lock, flags);
}

static void released(void *unused, struct binder_transaction *txn)
{
	unsigned long flags;

	if (!READ_ONCE(binder_inherit))
		return;
	raw_spin_lock_irqsave(&transfer_lock, flags);
	os4_drop_transfer(&transfers, (unsigned long)txn);
	raw_spin_unlock_irqrestore(&transfer_lock, flags);
}

static void restored(void *unused, struct binder_transaction *txn, struct task_struct *p)
{
	if (txn)
		released(unused, txn);
}

static struct kobject *qi_root;
static ssize_t inherit_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "QI_ENABLE:\t%d\n", READ_ONCE(binder_inherit));
}

static ssize_t inherit_store(struct kobject *obj, struct kobj_attribute *attr,
			     const char *buf, size_t count)
{
	bool state;
	int ret = os4_parse_switch(buf, count, 1, CAP_SYS_NICE, &state);

	if (ret)
		return ret;
	apply_inherit(state);
	return count;
}

static struct kobj_attribute qi_attr = __ATTR(inherit_enable, 0600, inherit_show, inherit_store);

static int __init qi_start(void)
{
	int ret;

	ret = register_trace_android_vh_free_oem_binder_struct(released, NULL);
	if (ret)
		return ret;
	ret = register_trace_android_vh_binder_restore_priority(restored, NULL);
	if (ret)
		goto undo_free;
	ret = register_trace_android_vh_binder_transaction_received(received, NULL);
	if (ret)
		goto undo_restore;
	ret = register_trace_android_vh_binder_proc_transaction_finish(sent, NULL);
	if (ret)
		goto undo_receive;
	ret = os4_commands(qi_commands, ARRAY_SIZE(qi_commands), true, true);
	if (!ret) {
		ret = os4_publish(&qi_root, "qos_inherit", &qi_attr);
		if (!ret)
			return 0;
		os4_commands(qi_commands, ARRAY_SIZE(qi_commands), true, false);
	}
	unregister_trace_android_vh_binder_proc_transaction_finish(sent, NULL);
undo_receive:
	unregister_trace_android_vh_binder_transaction_received(received, NULL);
undo_restore:
	unregister_trace_android_vh_binder_restore_priority(restored, NULL);
undo_free:
	unregister_trace_android_vh_free_oem_binder_struct(released, NULL);
	tracepoint_synchronize_unregister();
	os4_reset(QOS_BASE, -1);
	return ret;
}

static void __exit qi_stop(void)
{
	os4_unpublish(qi_root, &qi_attr);
	os4_commands(qi_commands, ARRAY_SIZE(qi_commands), true, false);
	unregister_trace_android_vh_binder_proc_transaction_finish(sent, NULL);
	unregister_trace_android_vh_binder_transaction_received(received, NULL);
	unregister_trace_android_vh_binder_restore_priority(restored, NULL);
	unregister_trace_android_vh_free_oem_binder_struct(released, NULL);
	tracepoint_synchronize_unregister();
	os4_reset(QOS_BASE, -1);
}
module_init(qi_start);
module_exit(qi_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale QoS control, queries and synchronous Binder inheritance");
