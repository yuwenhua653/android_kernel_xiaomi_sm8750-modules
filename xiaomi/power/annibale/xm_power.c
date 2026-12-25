// SPDX-License-Identifier: GPL-2.0-only
/* Annibale power diagnostics. See README.md for the Xiaomi interfaces. */
#define pr_fmt(fmt) "PowerDet:" fmt

#include <linux/device.h>
#include <linux/hashtable.h>
#include <linux/module.h>
#include <linux/pm_wakeup.h>
#include <linux/sched/cputime.h>
#include <linux/sched/signal.h>
#include <linux/slab.h>
#include <linux/workqueue.h>

#define MAX_HISTORY 8192
#define TOP_COUNT 5
#define TASK_SECONDS 20
#define WAKE_SECONDS 10

struct sample {
	struct hlist_node node;
	pid_t pid;
	u64 born, user, system;
	unsigned int epoch;
};

struct usage {
	pid_t pid, tgid;
	char comm[TASK_COMM_LEN], group[TASK_COMM_LEN];
	u64 user, system;
};

static struct sample *history;
static DEFINE_HASHTABLE(samples, 11);
static unsigned int generation;
static unsigned int cursor;
static u64 last_tick;
static struct kobject *power_dir;
static unsigned int task_period = TASK_SECONDS;
static unsigned int wake_period = WAKE_SECONDS;
static bool resetting;
static DEFINE_MUTEX(settings_lock);
static void report_tasks(struct work_struct *work);
static void report_wakeups(struct work_struct *work);
static DECLARE_DEFERRABLE_WORK(task_work, report_tasks);
static DECLARE_DEFERRABLE_WORK(wake_work, report_wakeups);

/* A single deferrable worker owns the bounded history. Recycle a stale
 * slot when a PID disappears and keep task pointers inside the RCU walk.
 */
static struct sample *previous(struct task_struct *task)
{
	struct sample *s;
	unsigned int i;

	hash_for_each_possible(samples, s, node, task->pid) {
		if (s->pid == task->pid)
			return s;
	}
	for (i = 0; i < MAX_HISTORY; i++) {
		s = &history[cursor++ % MAX_HISTORY];
		if (hash_hashed(&s->node)) {
			if (generation - s->epoch < 2)
				continue;
			hash_del(&s->node);
		}
		s->pid = task->pid;
		s->epoch = generation;
		hash_add(samples, &s->node, task->pid);
		return s;
	}
	return NULL;
}

static void record_usage(struct usage *top, struct task_struct *task,
			 u64 user, u64 system)
{
	int i;

	if (!user && !system)
		return;
	for (i = 0; i < TOP_COUNT; i++)
		if (top[i].user + top[i].system < user + system)
			break;
	if (i == TOP_COUNT)
		return;
	memmove(&top[i + 1], &top[i], sizeof(*top) * (TOP_COUNT - 1 - i));
	top[i].pid = task->pid;
	top[i].tgid = task->tgid;
	top[i].user = user;
	top[i].system = system;
	get_task_comm(top[i].comm, task);
	get_task_comm(top[i].group, task->group_leader);
}

static void arm_sample(struct delayed_work *work, unsigned int seconds)
{
	if (seconds)
		mod_delayed_work(system_freezable_wq, work,
				 round_jiffies_relative(seconds * HZ));
	else
		cancel_delayed_work(work);
}

static void report_tasks(struct work_struct *work)
{
	struct usage top[TOP_COUNT] = {};
	struct task_struct *group, *task;
	u64 now = ktime_get_ns();
	u64 elapsed = now - last_tick;
	int i;

	generation++;
	rcu_read_lock();
	for_each_process_thread(group, task) {
		struct sample *s;
		u64 user, system;

		if (READ_ONCE(task->flags) & PF_EXITING)
			continue;
		s = previous(task);
		if (!s)
			goto finish_walk;
		task_cputime_adjusted(task, &user, &system);
		if (s->epoch + 1 == generation && s->born == task->start_boottime &&
		    user >= s->user && system >= s->system)
			record_usage(top, task, user - s->user, system - s->system);
		s->born = task->start_boottime;
		s->user = user;
		s->system = system;
		s->epoch = generation;
	}
finish_walk:
	rcu_read_unlock();
	for (i = 0; elapsed && i < TOP_COUNT && top[i].pid; i++) {
		struct usage *p = &top[i];

		pr_info("Cpu usage:%llu%% user + %llu%% kernel, comm:%s, pid:%d, pcomm:%s, ppid:%d\n",
			div64_u64(min(p->user, elapsed) * 100, elapsed),
			div64_u64(min(p->system, elapsed) * 100, elapsed),
			p->comm, p->pid, p->group, p->tgid);
	}
	last_tick = now;
	mutex_lock(&settings_lock);
	arm_sample(&task_work, task_period);
	mutex_unlock(&settings_lock);
}

struct wake_info {
	const char *name;
	ktime_t time;
	unsigned long count;
};

static void report_wakeups(struct work_struct *work)
{
	struct wake_info last[2] = {};
	struct wakeup_source *ws;
	int idx, active = 0, i;

	idx = wakeup_sources_read_lock();
	for_each_wakeup_source(ws) {
		struct wake_info info;
		unsigned long flags;
		bool held;

		spin_lock_irqsave(&ws->lock, flags);
		held = ws->active;
		info.name = ws->name;
		info.time = ws->last_time;
		info.count = ws->active_count;
		spin_unlock_irqrestore(&ws->lock, flags);
		if (held) {
			if (++active <= 16)
				pr_info("active wake lock: %s, active_since: %lld ms, active_count: %lu\n",
					info.name, ktime_ms_delta(ktime_get(), info.time), info.count);
		} else if (info.time > last[0].time) {
			last[1] = last[0];
			last[0] = info;
		} else if (info.time > last[1].time) {
			last[1] = info;
		}
	}
	for (i = 0; !active && i < 2 && last[i].name; i++)
		pr_info("last %sactive wakeup source: %s, last_time:%lld ms, active_count: %lu\n",
			i ? "sec " : "", last[i].name, ktime_to_ms(last[i].time),
			last[i].count);
	wakeup_sources_read_unlock(idx);
	mutex_lock(&settings_lock);
	arm_sample(&wake_work, wake_period);
	mutex_unlock(&settings_lock);
}

static ssize_t period_show(struct kobject *obj, struct kobj_attribute *attr, char *buf);
static ssize_t period_store(struct kobject *obj, struct kobj_attribute *attr,
			    const char *buf, size_t count);
static struct kobj_attribute task_attr = __ATTR(task_print_period, 0644, period_show, period_store);
static struct kobj_attribute wake_attr = __ATTR(wakelock_print_period, 0644, period_show, period_store);
static struct kobj_attribute reset_attr = __ATTR(reset, 0644, period_show, period_store);

static ssize_t period_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	unsigned int value;

	mutex_lock(&settings_lock);
	value = attr == &reset_attr ? resetting : attr == &task_attr ? task_period : wake_period;
	mutex_unlock(&settings_lock);
	return sysfs_emit(buf, "%u\n", value);
}

static ssize_t period_store(struct kobject *obj, struct kobj_attribute *attr,
			    const char *buf, size_t count)
{
	unsigned int seconds = 0;

	if (attr == &reset_attr) {
		if (!sysfs_streq(buf, "reset"))
			return -EINVAL;
	} else if (kstrtouint(buf, 10, &seconds) || seconds > 86400) {
		return -EINVAL;
	}
	mutex_lock(&settings_lock);
	resetting = attr == &reset_attr;
	if (attr == &task_attr || resetting) {
		task_period = resetting ? TASK_SECONDS : seconds;
		arm_sample(&task_work, task_period);
	}
	if (attr == &wake_attr || resetting) {
		wake_period = resetting ? WAKE_SECONDS : seconds;
		arm_sample(&wake_work, wake_period);
	}
	mutex_unlock(&settings_lock);
	return count;
}

static struct attribute *power_attrs[] = {
	&task_attr.attr, &wake_attr.attr, &reset_attr.attr, NULL,
};
ATTRIBUTE_GROUPS(power);

static int __init powerdet_init(void)
{
	int ret;

	history = kvcalloc(MAX_HISTORY, sizeof(*history), GFP_KERNEL);
	if (!history)
		return -ENOMEM;
	power_dir = kobject_create_and_add("xm_power", NULL);
	if (!power_dir) {
		kvfree(history);
		return -ENOMEM;
	}
	ret = sysfs_create_groups(power_dir, power_groups);
	if (ret) {
		kobject_put(power_dir);
		kvfree(history);
		return ret;
	}
	mutex_lock(&settings_lock);
	arm_sample(&wake_work, wake_period);
	arm_sample(&task_work, task_period);
	mutex_unlock(&settings_lock);
	return 0;
}

static void __exit powerdet_exit(void)
{
	sysfs_remove_groups(power_dir, power_groups);
	mutex_lock(&settings_lock);
	task_period = 0;
	wake_period = 0;
	mutex_unlock(&settings_lock);
	cancel_delayed_work_sync(&task_work);
	cancel_delayed_work_sync(&wake_work);
	kobject_put(power_dir);
	kvfree(history);
}

module_init(powerdet_init);
module_exit(powerdet_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale CPU and wakeup source diagnostics");
