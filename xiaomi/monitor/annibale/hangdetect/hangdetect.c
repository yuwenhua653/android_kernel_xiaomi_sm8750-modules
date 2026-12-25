// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (C) 2024.
 * Annibale diagnostic port of MiCode bixi-v-oss Xiaomi hang detection.
 * Retain the Monitor_Hang control and notification interface. Do not
 * reboot the device, signal tasks or record userspace or kernel stacks.
 */
#define pr_fmt(fmt) "hang_detect: " fmt
#include <linux/cred.h>
#include <linux/jiffies.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/poll.h>
#include <linux/sched/signal.h>
#include <linux/uaccess.h>
#include <linux/workqueue.h>
#include "hang_detect.h"

#define MAX_WATCH_NAMES 32
#define BOOT_GRACE_SECONDS 120
#define BOOT_TICKS 9

struct hang_state {
	unsigned int timeout;
	unsigned int remaining;
	bool enabled;
	bool stopped;
	bool ready;
	bool boot_monitor;
	bool unloading;
	s64 sf_state;
	unsigned int nr_names;
	char names[MAX_WATCH_NAMES][TASK_COMM_LEN];
};

static DEFINE_MUTEX(hang_lock);
static DECLARE_WAIT_QUEUE_HEAD(hang_wait);
static struct hang_state state;

static int update_names(struct hang_state *s, const char *name, bool add)
{
	unsigned int i;

	if (!name[0])
		return -EINVAL;
	for (i = 0; i < s->nr_names; i++) {
		if (strcmp(s->names[i], name))
			continue;
		if (!add) {
			s->nr_names--;
			if (i < s->nr_names)
				memcpy(s->names[i], s->names[s->nr_names], TASK_COMM_LEN);
		}
		return 0;
	}
	if (!add)
		return 0;
	if (s->nr_names == MAX_WATCH_NAMES)
		return -ENOSPC;
	strscpy(s->names[s->nr_names], name, TASK_COMM_LEN);
	s->nr_names++;
	return 0;
}

/* The Xiaomi allowlist pauses countdown until all named tasks exist. */
static bool names_present(const struct hang_state *s)
{
	struct task_struct *p;
	unsigned long missing;
	unsigned int i;

	if (s->boot_monitor || !s->nr_names)
		return true;
	missing = GENMASK(s->nr_names - 1, 0);
	rcu_read_lock();
	for_each_process(p) {
		for_each_set_bit(i, &missing, s->nr_names)
			if (str_has_prefix(p->comm, s->names[i]))
				__clear_bit(i, &missing);
		if (!missing)
			break;
	}
	rcu_read_unlock();
	return !missing;
}

static int monitor_hang_kick(struct hang_state *s, int seconds)
{
	if (seconds < 0)
		return -EINVAL;
	if (seconds)
		s->timeout = max_t(unsigned int, 3, DIV_ROUND_UP((unsigned int)seconds, HD_INTER));
	s->remaining = s->timeout;
	s->enabled = seconds != 0;
	s->ready = false;
	return 0;
}

static bool advance_countdown(struct hang_state *s)
{
	if (!s->enabled)
		return false;
	if (!s->remaining) {
		s->enabled = false;
		return true;
	}
	if (s->remaining-- == 2)
		s->ready = true;
	return false;
}

static void monitor_tick(struct work_struct *work);
static DECLARE_DELAYED_WORK(hang_work, monitor_tick);
static unsigned long grace_deadline;

/* Only active monitors need a timer. A kick must not postpone a pending
 * tick. Cancellation here is nonblocking because the worker takes hang_lock.
 */
static void update_timer_locked(void)
{
	unsigned long now = jiffies;
	unsigned long delay = HD_INTER * HZ;

	lockdep_assert_held(&hang_lock);
	if (!state.enabled || state.unloading) {
		cancel_delayed_work(&hang_work);
		return;
	}
	if (time_before(now, grace_deadline))
		delay = grace_deadline - now;
	queue_delayed_work(system_freezable_wq, &hang_work, delay);
}

static void monitor_tick(struct work_struct *work)
{
	bool notify = false, expired = false;

	mutex_lock(&hang_lock);
	if (state.enabled && !state.unloading) {
		if (names_present(&state)) {
			notify = state.remaining == 2;
			expired = advance_countdown(&state);
		}
		if (state.enabled)
			update_timer_locked();
	}
	mutex_unlock(&hang_lock);
	if (notify)
		wake_up_interruptible_poll(&hang_wait, EPOLLIN);
	if (expired)
		pr_warn_ratelimited("Monitor_Hang heartbeat timed out\n");
}

static __poll_t monitor_hang_poll(struct file *file, poll_table *wait)
{
	__poll_t mask = 0;

	poll_wait(file, &hang_wait, wait);
	mutex_lock(&hang_lock);
	if (state.ready) {
		mask = EPOLLIN;
		state.ready = false;
	}
	mutex_unlock(&hang_lock);
	return mask;
}

/* The device is an ioctl/poll endpoint. The Xiaomi read ABI returns EOF. */
static ssize_t monitor_hang_read(struct file *file, char __user *buf,
				 size_t count, loff_t *pos)
{
	return 0;
}

static ssize_t monitor_hang_write(struct file *file, const char __user *buf,
				  size_t count, loff_t *pos)
{
	char command;

	if (!uid_eq(current_euid(), GLOBAL_ROOT_UID) || task_tgid_nr(current) != 1)
		return -EPERM;
	if (count != 1)
		return -EINVAL;
	if (get_user(command, buf))
		return -EFAULT;
	if (command != '0' && command != '1')
		return -EINVAL;
	mutex_lock(&hang_lock);
	if (command == '0') {
		state.enabled = false;
		state.stopped = true;
		state.ready = false;
	} else if (state.stopped) {
		state.enabled = state.timeout != 0;
		state.stopped = false;
		state.remaining = state.timeout;
	}
	update_timer_locked();
	mutex_unlock(&hang_lock);
	return count;
}

static long monitor_hang_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	void __user *ptr = (void __user *)arg;
	char name[TASK_COMM_LEN] = {};
	uid_t uid = __kuid_val(current_euid());
	s64 value;
	int ret;

	/* Check each caller, including clients which receive a passed fd. */
	if (uid != 0 && uid != 1000 && uid != 1003)
		return -EPERM;
	switch (cmd) {
	case HANG_KICK:
		if (uid == 1003)
			return -EPERM;
		/* Despite _IOR, the timeout is an immediate number of seconds. */
		mutex_lock(&hang_lock);
		ret = monitor_hang_kick(&state, (int)arg);
		if (!ret)
			update_timer_locked();
		mutex_unlock(&hang_lock);
		return ret;
	case HANG_SET_SF_STATE:
		if (strncmp(current->comm, "surfaceflinger", 10) &&
		    strncmp(current->comm, "SWWatchDog", 10))
			return -EPERM;
		if (copy_from_user(&value, ptr, sizeof(value)))
			return -EFAULT;
		mutex_lock(&hang_lock);
		state.sf_state = value;
		mutex_unlock(&hang_lock);
		return 0;
	case HANG_GET_SF_STATE:
		mutex_lock(&hang_lock);
		value = state.sf_state;
		mutex_unlock(&hang_lock);
		return copy_to_user(ptr, &value, sizeof(value)) ? -EFAULT : 0;
	case HANG_ADD_WHITE_LIST:
	case HANG_DEL_WHITE_LIST:
		if (uid == 1003)
			return -EPERM;
		if (copy_from_user(name, ptr, TASK_COMM_LEN - 1))
			return -EFAULT;
		mutex_lock(&hang_lock);
		ret = update_names(&state, name, cmd == HANG_ADD_WHITE_LIST);
		mutex_unlock(&hang_lock);
		return ret;
	default:
		return -ENOTTY;
	}
}

static const struct file_operations hang_ops = {
	.owner = THIS_MODULE,
	.poll = monitor_hang_poll,
	.read = monitor_hang_read,
	.write = monitor_hang_write,
	.unlocked_ioctl = monitor_hang_ioctl,
#ifdef CONFIG_COMPAT
	.compat_ioctl = monitor_hang_ioctl,
#endif
	.llseek = no_llseek,
};

static struct miscdevice hang_device = {
	.minor = MISC_DYNAMIC_MINOR,
	.name = "Monitor_Hang",
	.fops = &hang_ops,
};

static int __init monitor_hang_init(void)
{
	struct device_node *np;
	u32 enabled = 0;
	int ret;

	np = of_find_node_by_name(NULL, "monitorhang");
	if (np) {
		of_property_read_u32(np, "enabled", &enabled);
		of_node_put(np);
	}
	if (enabled) {
		state.boot_monitor = true;
		monitor_hang_kick(&state, BOOT_TICKS * HD_INTER);
	}
	grace_deadline = jiffies + BOOT_GRACE_SECONDS * HZ;
	ret = misc_register(&hang_device);
	if (ret)
		return ret;
	mutex_lock(&hang_lock);
	if (state.enabled)
		update_timer_locked();
	mutex_unlock(&hang_lock);
	return 0;
}

static void __exit monitor_hang_exit(void)
{
	misc_deregister(&hang_device);
	mutex_lock(&hang_lock);
	state.unloading = true;
	mutex_unlock(&hang_lock);
	cancel_delayed_work_sync(&hang_work);
}

module_init(monitor_hang_init);
module_exit(monitor_hang_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Xiaomi Monitor_Hang watchdog diagnostics");
