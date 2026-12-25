// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (C) 2024 Xiaomi Inc.
 * Bounded annibale variant of MiCode bixi-v-oss drivers/mihw/unionpower.
 */
#include <linux/compat.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/sched/signal.h>
#include <linux/workqueue.h>
#include "frame_policy.h"

struct frame_event {
	__u32 pid, start;
	__u64 frame_time, frame_id;
	__s64 frame_interval, seconds, nsec;
};

#define BUFFER_QUEUE _IOW('g', 1, struct frame_event)
#define BUFFER_VSYNC _IOW('g', 5, struct frame_event)
static_assert(sizeof(struct frame_event) == 48);
static_assert(BUFFER_QUEUE == 0x40306701);
static_assert(BUFFER_VSYNC == 0x40306705);

static int VSYNC_GAP = 10000;
static int VSYNC_TIMEOUT = 10;
static int JANK_TIMEOUT = 83000;
static int JANK_LIMIT;
static int NICE_MORE_LIMIT = 3;
static int FRAME_MONITOR_ENABLE;
module_param(VSYNC_GAP, int, 0644);
module_param(VSYNC_TIMEOUT, int, 0644);
module_param(JANK_TIMEOUT, int, 0644);
module_param(JANK_LIMIT, int, 0644);
module_param(NICE_MORE_LIMIT, int, 0644);

struct channel {
	pid_t pid;
	u64 born, seen, valid_us;
	struct frame_history history;
};

static DEFINE_MUTEX(frame_lock);
static struct channel channels[32];
static struct kobject *up_dir;
static struct proc_dir_entry *up_proc;
static bool jank;
static void expire_frames(struct work_struct *work);
static DECLARE_DEFERRABLE_WORK(expire_work, expire_frames);

static void update_jank(u64 now)
{
	unsigned int timeout = clamp(READ_ONCE(JANK_TIMEOUT), 0, 1000000);
	u64 next = U64_MAX;
	bool active;
	int i;

	lockdep_assert_held(&frame_lock);
	if (!timeout)
		timeout = 83000;
	for (i = 0; i < ARRAY_SIZE(channels); i++) {
		struct channel *c = &channels[i];

		if (!c->history.jank)
			continue;
		if (now >= c->seen + timeout) {
			c->history.jank = false;
			continue;
		}
		next = min(next, c->seen + timeout - now);
	}
	active = next != U64_MAX;
	if (active)
		mod_delayed_work(system_freezable_wq, &expire_work, usecs_to_jiffies(next));
	if (active != jank) {
		WRITE_ONCE(jank, active);
		if (up_dir)
			sysfs_notify(up_dir, NULL, "frame_jank");
	}
}

static void expire_frames(struct work_struct *work)
{
	mutex_lock(&frame_lock);
	update_jank(ktime_get_ns() / NSEC_PER_USEC);
	mutex_unlock(&frame_lock);
}

static int set_enabled(const char *arg, const struct kernel_param *kp)
{
	int val;

	if (kstrtoint(arg, 10, &val) || (val != 0 && val != 1))
		return -EINVAL;
	mutex_lock(&frame_lock);
	WRITE_ONCE(FRAME_MONITOR_ENABLE, val);
	if (!val) {
		memset(channels, 0, sizeof(channels));
		update_jank(ktime_get_ns() / NSEC_PER_USEC);
	}
	mutex_unlock(&frame_lock);
	return 0;
}

static const struct kernel_param_ops enable_ops = {
	.set = set_enabled,
	.get = param_get_int,
};

module_param_cb(FRAME_MONITOR_ENABLE, &enable_ops, &FRAME_MONITOR_ENABLE, 0644);
__MODULE_PARM_TYPE(FRAME_MONITOR_ENABLE, "int");

/* Keep each app's events in its own channel, bound to its process lifetime. */
static struct channel *find_channel(u64 now, bool create)
{
	struct channel *oldest = &channels[0];
	u64 born = current->group_leader->start_boottime;
	int i;

	for (i = 0; i < ARRAY_SIZE(channels); i++) {
		struct channel *c = &channels[i];

		if (c->pid == current->tgid && c->born == born) {
			if (now <= c->seen + c->valid_us)
				return c;
			oldest = c;
			break;
		}
		if (c->seen < oldest->seen)
			oldest = c;
	}
	if (!create)
		return NULL;
	*oldest = (struct channel){ .pid = current->tgid, .born = born };
	return oldest;
}

static long frame_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct frame_event e;
	struct channel *channel;
	u64 now, stamp;
	bool vsync = cmd == BUFFER_VSYNC;
	char comm[TASK_COMM_LEN];

	if (!vsync && cmd != BUFFER_QUEUE)
		return -ENOTTY;
	if (!READ_ONCE(FRAME_MONITOR_ENABLE))
		return 0;
	if (copy_from_user(&e, (void __user *)arg, sizeof(e)))
		return -EFAULT;
	if (e.pid != current->tgid)
		return -EPERM;
	if (vsync && current->pid != current->tgid)
		return 0;
	if (!vsync && strcmp(get_task_comm(comm, current), "RenderThread"))
		return 0;
	if (e.seconds < 0 || e.seconds > S64_MAX / NSEC_PER_SEC ||
	    e.nsec < 0 || e.nsec >= NSEC_PER_SEC)
		return -EINVAL;
	if (vsync && (e.frame_interval < NSEC_PER_MSEC || e.frame_interval > NSEC_PER_SEC))
		return -EINVAL;
	stamp = (u64)e.seconds * USEC_PER_SEC + e.nsec / NSEC_PER_USEC;
	mutex_lock(&frame_lock);
	if (!FRAME_MONITOR_ENABLE)
		goto done;
	now = ktime_get_ns() / NSEC_PER_USEC;
	channel = find_channel(now, vsync);
	if (!channel)
		goto done;
	if (vsync) {
		unsigned int interval = e.frame_interval / NSEC_PER_USEC;

		channel->valid_us = interval * clamp(READ_ONCE(VSYNC_TIMEOUT), 1, 120);
		add_vsync(&channel->history, e.frame_id, stamp, interval,
			  clamp(READ_ONCE(VSYNC_GAP), 0, 1000000));
	} else {
		queue_frame(&channel->history, e.frame_id, stamp,
			    clamp(READ_ONCE(JANK_LIMIT), 0, 120),
			    clamp(READ_ONCE(NICE_MORE_LIMIT), 1, 120));
	}
	channel->seen = now;
	update_jank(now);
done:
	mutex_unlock(&frame_lock);
	return 0;
}

static const struct proc_ops frame_ops = {
	.proc_ioctl = frame_ioctl,
#ifdef CONFIG_COMPAT
	.proc_compat_ioctl = frame_ioctl,
#endif
};

static ssize_t frame_jank_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", READ_ONCE(jank));
}

static struct kobj_attribute frame_jank_attr = __ATTR_RO(frame_jank);

static int __init up_init(void)
{
	int ret;

	up_dir = kobject_create_and_add("unionpower", NULL);
	if (!up_dir)
		return -ENOMEM;
	ret = sysfs_create_file(up_dir, &frame_jank_attr.attr);
	if (ret)
		goto put;
	up_proc = proc_mkdir("unionpower", NULL);
	if (up_proc && proc_create("ioctl", 0664, up_proc, &frame_ops))
		return 0;
	proc_remove(up_proc);
	sysfs_remove_file(up_dir, &frame_jank_attr.attr);
	ret = -ENOMEM;
put:
	kobject_put(up_dir);
	return ret;
}

static void __exit up_exit(void)
{
	proc_remove(up_proc);
	cancel_delayed_work_sync(&expire_work);
	sysfs_remove_file(up_dir, &frame_jank_attr.attr);
	kobject_put(up_dir);
}

module_init(up_init);
module_exit(up_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale per-process render frame monitor");
