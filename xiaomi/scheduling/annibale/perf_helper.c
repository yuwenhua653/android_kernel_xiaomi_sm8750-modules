// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale perflock diagnostics. Names and text formats follow the public
 * MiCode bixi perflock API. No direct MM, WALT or cgroup modifications.
 */
#include <linux/cred.h>
#include <linux/kobject.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/proc_fs.h>
#include <linux/rtc.h>
#include <linux/sched/signal.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/timekeeping.h>
#include <linux/uaccess.h>
#include <trace/events/sched.h>

#include "annibale_sched.h"

#define DISABLED_MS	60000

static bool services;
module_param(services, bool, 0400);
MODULE_PARM_DESC(services, "Create the root-only perflock and scheduler interfaces at load");

struct perf_event_line {
	char *text;
	time64_t when;
	u32 count;
};

struct perf_log {
	struct perf_event_line *lines;
	unsigned int capacity;
	unsigned int max_length;
	unsigned int head;
	unsigned int used;
	bool merge;
};

static DEFINE_MUTEX(log_lock);
static struct perf_event_line events[2048], exceptions[128];
static struct perf_log records_log = {
	.lines = events,
	.capacity = ARRAY_SIZE(events),
	.max_length = 128,
};
static struct perf_log exceptions_log = {
	.lines = exceptions,
	.capacity = ARRAY_SIZE(exceptions),
	.max_length = 1024,
	.merge = true,
};

/* Take ownership of text, including when an exception is coalesced. */
static void append_record(struct perf_log *log, char *text)
{
	struct perf_event_line *line;
	unsigned int i;

	mutex_lock(&log_lock);
	if (log->merge) {
		for (i = 0; i < log->used; i++) {
			line = &log->lines[i];
			if (!strcmp(line->text, text)) {
				if (line->count < U32_MAX)
					line->count++;
				kfree(text);
				goto out;
			}
		}
	}
	line = &log->lines[log->head];
	kfree(line->text);
	line->text = text;
	line->when = ktime_get_real_seconds();
	line->count = 1;
	log->head = (log->head + 1) % log->capacity;
	if (log->used < log->capacity)
		log->used++;
out:
	mutex_unlock(&log_lock);
}

static void clear_records(struct perf_log *log)
{
	while (log->used) {
		struct perf_event_line *line = &log->lines[--log->used];

		kfree(line->text);
		line->text = NULL;
	}
	log->head = 0;
}

static ssize_t log_write(struct file *file, const char __user *user, size_t size, loff_t *pos)
{
	struct perf_log *log = pde_data(file_inode(file));
	size_t len = size;
	char *text;

	if (!len || len > log->max_length)
		return -EINVAL;
	text = memdup_user_nul(user, len);
	if (IS_ERR(text))
		return PTR_ERR(text);
	if (text[len - 1] == '\n')
		text[--len] = '\0';
	if (!len || memchr(text, 0, len) || memchr(text, '\n', len) || memchr(text, '\r', len)) {
		kfree(text);
		return -EINVAL;
	}
	append_record(log, text);
	return size;
}

static int log_show(struct seq_file *seq, void *unused)
{
	struct perf_log *log = seq->private;
	struct perf_event_line *line;
	struct rtc_time utc;
	unsigned int idx, i;

	mutex_lock(&log_lock);
	idx = (log->head + log->capacity - log->used) % log->capacity;
	for (i = 0; i < log->used; i++) {
		line = &log->lines[idx];
		rtc_time64_to_tm(line->when, &utc);
		seq_printf(seq, "%d-%02d-%02d %02d:%02d:%02d UTC { %s",
			   utc.tm_year + 1900, utc.tm_mon + 1, utc.tm_mday,
			   utc.tm_hour, utc.tm_min, utc.tm_sec, line->text);
		if (log->merge)
			seq_printf(seq, " count = %u", line->count);
		seq_puts(seq, " }\n");
		idx = (idx + 1) % log->capacity;
	}
	mutex_unlock(&log_lock);
	return 0;
}

static int log_open(struct inode *inode, struct file *file)
{
	return single_open(file, log_show, pde_data(inode));
}

static const struct proc_ops log_ops = {
	.proc_open = log_open,
	.proc_read = seq_read,
	.proc_write = log_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static int service_pid_show(struct seq_file *seq, void *unused)
{
	const char *name = seq->private;
	bool kernel = name[0] == 'k';
	struct task_struct *p, *t;
	char comm[TASK_COMM_LEN];
	int pid = 0;

	rcu_read_lock();
	for_each_process(p) {
		if (kernel != !!(p->flags & PF_KTHREAD))
			continue;
		if (!kernel && __kuid_val(task_uid(p)) != 1003)
			continue;
		get_task_comm(comm, p);
		if (strcmp(comm, kernel ? name : "surfaceflinger"))
			continue;
		if (!strcmp(name, "RenderEngine")) {
			for_each_thread(p, t) {
				get_task_comm(comm, t);
				if (!strcmp(comm, name)) {
					pid = task_pid_vnr(t);
					break;
				}
			}
		} else {
			pid = task_pid_vnr(p);
		}
		break;
	}
	rcu_read_unlock();
	seq_printf(seq, "%d\n", pid);
	return 0;
}

static struct {
	const char *path;
	const char *comm;
	struct proc_dir_entry *entry;
} pid_nodes[] = {
	{ "kswapd_pid", "kswapd0" },
	{ "kcompactd_pid", "kcompactd0" },
	{ "sfui_pid", "surfaceflinger" },
	{ "sfre_pid", "RenderEngine" },
};

static struct proc_dir_entry *records_entry, *exceptions_entry;
static struct kobject *sched_assi;
static DEFINE_MUTEX(assist_lock);
static unsigned int waiting_ms = DISABLED_MS;
static unsigned int running_ms = DISABLED_MS;
static atomic64_t long_waits, long_slices;

static struct observed_slice {
	pid_t pid;
	u64 started;
} slices[ANNIBALE_CPUS];

static void count_wait(void *data, struct task_struct *p, u64 delay)
{
	unsigned int limit = READ_ONCE(waiting_ms);

	if (limit < DISABLED_MS && delay >= (u64)limit * NSEC_PER_MSEC)
		atomic64_inc(&long_waits);
}

static void count_slice(void *data, bool preempt, struct task_struct *prev,
			struct task_struct *next, unsigned int state)
{
	unsigned int cpu = task_cpu(prev);
	unsigned int limit = READ_ONCE(running_ms);
	struct observed_slice *s;
	u64 end;

	if (cpu >= ANNIBALE_CPUS || limit == DISABLED_MS)
		return;
	/* sched_switch runs under the runqueue lock, one writer per CPU. */
	s = &slices[cpu];
	end = prev->se.sum_exec_runtime;
	if (s->pid && s->pid == prev->pid && end >= s->started &&
	    end - s->started >= (u64)limit * NSEC_PER_MSEC)
		atomic64_inc(&long_slices);
	s->pid = next->pid;
	s->started = next->se.sum_exec_runtime;
}

static int configure_limit(unsigned int *limit, unsigned int ms)
{
	int ret = 0;

	if (!ms || ms > DISABLED_MS)
		return -ERANGE;
	mutex_lock(&assist_lock);
	if (*limit == DISABLED_MS && ms < DISABLED_MS) {
		if (limit == &running_ms)
			ret = register_trace_sched_switch(count_slice, NULL);
		else
			ret = register_trace_sched_stat_wait(count_wait, NULL);
	} else if (*limit < DISABLED_MS && ms == DISABLED_MS) {
		if (limit == &running_ms)
			unregister_trace_sched_switch(count_slice, NULL);
		else
			unregister_trace_sched_stat_wait(count_wait, NULL);
		tracepoint_synchronize_unregister();
		if (limit == &running_ms)
			memset(slices, 0, sizeof(slices));
	}
	if (!ret)
		WRITE_ONCE(*limit, ms);
	mutex_unlock(&assist_lock);
	return ret;
}

static ssize_t limit_show(struct kobject *obj, struct kobj_attribute *attr, char *buf);
static ssize_t limit_store(struct kobject *obj, struct kobj_attribute *attr,
			   const char *buf, size_t count);

static struct kobj_attribute wait_attr = __ATTR(sched_long_runnable, 0600, limit_show, limit_store);
static struct kobj_attribute run_attr = __ATTR(sched_long_running, 0600, limit_show, limit_store);

static ssize_t limit_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", attr == &run_attr ?
			  READ_ONCE(running_ms) : READ_ONCE(waiting_ms));
}

static ssize_t limit_store(struct kobject *obj, struct kobj_attribute *attr,
			   const char *buf, size_t count)
{
	unsigned int ms;
	int ret = kstrtouint(buf, 10, &ms);

	if (ret)
		return ret;
	ret = configure_limit(attr == &run_attr ? &running_ms : &waiting_ms, ms);
	if (ret)
		return ret;
	return count;
}

static ssize_t slow_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "runnable=%lld running=%lld\n",
			  atomic64_read(&long_waits), atomic64_read(&long_slices));
}

static struct kobj_attribute slow_attr = __ATTR(counts, 0400, slow_show, NULL);
static struct attribute *assist_attrs[] = {
	&wait_attr.attr,
	&run_attr.attr,
	&slow_attr.attr,
	NULL,
};
static const struct attribute_group assist_group = { .attrs = assist_attrs };

static void remove_services(void)
{
	unsigned int i;

	configure_limit(&running_ms, DISABLED_MS);
	configure_limit(&waiting_ms, DISABLED_MS);
	if (sched_assi)
		kobject_put(sched_assi);
	for (i = 0; i < ARRAY_SIZE(pid_nodes); i++)
		proc_remove(pid_nodes[i].entry);
	proc_remove(exceptions_entry);
	proc_remove(records_entry);
	clear_records(&exceptions_log);
	clear_records(&records_log);
}

static int __init helper_init(void)
{
	unsigned int i;
	int ret = -ENOMEM;

	if (!services)
		return 0;
	records_entry = proc_create_data("perflock_records", 0600, NULL, &log_ops, &records_log);
	if (!records_entry)
		goto fail;
	exceptions_entry = proc_create_data("perflock_exception", 0600, NULL,
					    &log_ops, &exceptions_log);
	if (!exceptions_entry)
		goto fail;
	for (i = 0; i < ARRAY_SIZE(pid_nodes); i++) {
		pid_nodes[i].entry = proc_create_single_data(pid_nodes[i].path, 0400, NULL,
							     service_pid_show,
							     (void *)pid_nodes[i].comm);
		if (!pid_nodes[i].entry)
			goto fail;
	}
	sched_assi = kobject_create_and_add("sched_assi", &THIS_MODULE->mkobj.kobj);
	if (!sched_assi)
		goto fail;
	ret = sysfs_create_group(sched_assi, &assist_group);
	if (!ret)
		return 0;
fail:
	remove_services();
	return ret;
}

static void __exit helper_exit(void)
{
	if (sched_assi) {
		sysfs_remove_group(sched_assi, &assist_group);
		remove_services();
	}
}

module_init(helper_init);
module_exit(helper_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale perflock logs and scheduler delay diagnostics");
