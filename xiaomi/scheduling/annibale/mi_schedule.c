// SPDX-License-Identifier: GPL-2.0-only
/* Per-UID task runtime on annibale, without private scheduler fields. */
#include <linux/cred.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/sched.h>
#include <linux/spinlock.h>
#include <trace/events/sched.h>

#include "annibale_sched.h"

static DEFINE_MUTEX(tracking_lock);
static DEFINE_RAW_SPINLOCK(runtime_lock);
static struct annibale_runtime runtime_data = { .uid = -1 };
static bool tracking_ready;
static bool tracking_hooked;

static void account_runtime(void *unused, struct task_struct *task, u64 delta,
			    u64 vruntime)
{
	/* Capture the measurement window before filtering outside the lock. */
	u64 generation = smp_load_acquire(&runtime_data.generation);
	unsigned long flags;
	unsigned int cpu = task_cpu(task);
	u32 uid;

	if (!delta || cpu >= ANNIBALE_CPUS || (task->flags & PF_KTHREAD))
		return;
	uid = __kuid_val(task_uid(task));
	if (uid != READ_ONCE(runtime_data.uid))
		return;

	raw_spin_lock_irqsave(&runtime_lock, flags);
	/* A same-UID reset or a switch away and back also invalidates delta. */
	if (generation == runtime_data.generation &&
	    runtime_data.uid >= 0 && uid == runtime_data.uid)
		runtime_data.cpu_ns[cpu] += delta;
	raw_spin_unlock_irqrestore(&runtime_lock, flags);
}

int annibale_pkg_snapshot(struct annibale_runtime *snapshot)
{
	unsigned long flags;

	if (!snapshot)
		return -EINVAL;
	raw_spin_lock_irqsave(&runtime_lock, flags);
	*snapshot = runtime_data;
	snapshot->time_ns = ktime_get_ns();
	raw_spin_unlock_irqrestore(&runtime_lock, flags);
	return snapshot->uid < 0 ? -ENODATA : 0;
}
EXPORT_SYMBOL_GPL(annibale_pkg_snapshot);

/* Re-selecting the same UID also starts a fresh measurement window. */
static int select_uid(int uid)
{
	unsigned long flags;
	int ret;

	if (tracking_ready && uid >= 0 && !tracking_hooked) {
		ret = register_trace_sched_stat_runtime(account_runtime, NULL);
		if (ret)
			return ret;
		tracking_hooked = true;
	}
	raw_spin_lock_irqsave(&runtime_lock, flags);
	WRITE_ONCE(runtime_data.uid, uid);
	memset(runtime_data.cpu_ns, 0, sizeof(runtime_data.cpu_ns));
	/* Publish the new UID and empty counters together to account_runtime(). */
	smp_store_release(&runtime_data.generation, runtime_data.generation + 1);
	raw_spin_unlock_irqrestore(&runtime_lock, flags);

	if (uid < 0 && tracking_hooked) {
		unregister_trace_sched_stat_runtime(account_runtime, NULL);
		tracepoint_synchronize_unregister();
		tracking_hooked = false;
	}
	return 0;
}

static int set_uid(const char *value, const struct kernel_param *kp)
{
	int uid, ret = kstrtoint(value, 10, &uid);

	if (ret)
		return ret;
	if (uid < -1)
		return -ERANGE;
	mutex_lock(&tracking_lock);
	ret = select_uid(uid);
	mutex_unlock(&tracking_lock);
	return ret;
}

static const struct kernel_param_ops uid_ops = {
	.set = set_uid,
	.get = param_get_int,
};
module_param_cb(tracked_uid, &uid_ops, &runtime_data.uid, 0600);
__MODULE_PARM_TYPE(tracked_uid, "int");
MODULE_PARM_DESC(tracked_uid, "Android UID in the initial namespace, -1 disables accounting");

static int get_runtime(char *buf, const struct kernel_param *kp)
{
	struct annibale_runtime data;
	int cpu, len;

	if (annibale_pkg_snapshot(&data))
		return sysfs_emit(buf, "disabled\n");
	len = sysfs_emit(buf, "uid=%d generation=%llu time_ns=%llu cpu_ns=",
			 data.uid, data.generation, data.time_ns);
	for (cpu = 0; cpu < ANNIBALE_CPUS; cpu++)
		len += sysfs_emit_at(buf, len, "%llu%c", data.cpu_ns[cpu],
				     cpu == ANNIBALE_CPUS - 1 ? '\n' : ' ');
	return len;
}

static const struct kernel_param_ops runtime_ops = { .get = get_runtime };
module_param_cb(package_runtime, &runtime_ops, NULL, 0400);

static int __init tracking_init(void)
{
	int ret;

	mutex_lock(&tracking_lock);
	tracking_ready = true;
	ret = select_uid(runtime_data.uid);
	if (ret)
		tracking_ready = false;
	mutex_unlock(&tracking_lock);
	return ret;
}

static void __exit tracking_exit(void)
{
	mutex_lock(&tracking_lock);
	tracking_ready = false;
	select_uid(-1);
	mutex_unlock(&tracking_lock);
}

module_init(tracking_init);
module_exit(tracking_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale UID runtime accounting");
