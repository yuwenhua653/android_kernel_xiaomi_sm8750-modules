// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale HyperOS 4 RSS diagnostics. Interface reference: the public GPL
 * dada-closed-modules ported/rss_monitor (see README). No OEM objects.
 */
#include <linux/cred.h>
#include <linux/hash.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/sched.h>
#include <linux/seq_file.h>
#include <linux/tracepoint.h>
#include <linux/workqueue.h>
#include <net/genetlink.h>
#include <trace/events/kmem.h>
#include <trace/events/sched.h>
#include "rss_policy.h"

#define BUCKET_BITS 10
#define MAX_ENTRIES 4096

struct rss_entry {
	struct hlist_node node;
	pid_t tgid;
	u64 birth;
	u64 pages[NR_MM_COUNTERS];
	unsigned long last;
	bool reported;
};

struct rss_event {
	struct work_struct work;
	u32 pid, ppid, uid;
	char comm[TASK_COMM_LEN];
	u64 before[NR_MM_COUNTERS], after[NR_MM_COUNTERS];
};

static const struct genl_multicast_group groups[] = {
	{ .name = "events", .cap_sys_admin = 1 },
};

static struct genl_family family = {
	.name = "RSS_MONITOR",
	.version = 1,
	.maxattr = 7,
	.module = THIS_MODULE,
	.mcgrps = groups,
	.n_mcgrps = ARRAY_SIZE(groups),
};

static const char * const controls[] = {
	[ENABLE] = "enable", [RSS_KB] = "rss_threshold", [TIME_MS] = "time_threshold",
	[DEBUG_STATS] = "debug", [RATE] = "event_threshold",
	[PENDING] = "max_pending_works", [STATS] = "stats",
};
static unsigned long settings[STATS] = {
	[RSS_KB] = 3072, [TIME_MS] = 2500, [RATE] = 10, [PENDING] = 256,
};
static struct hlist_head table[1 << BUCKET_BITS];
static DEFINE_SPINLOCK(table_lock);
static DEFINE_MUTEX(control_lock);
static struct workqueue_struct *events;
static struct tracepoint *exit_tp;
static struct proc_dir_entry *dir;
static unsigned int used, entries;
static unsigned long window;
static atomic_t pending = ATOMIC_INIT(0);
static atomic64_t dropped, samples, total_ns;

static void send_event(struct work_struct *work)
{
	struct rss_event *e = container_of(work, struct rss_event, work);
	struct sk_buff *skb = genlmsg_new(256, GFP_KERNEL);
	void *hdr;
	int ret;

	if (!skb)
		goto drop;
	hdr = genlmsg_put(skb, 0, 0, &family, 0, 0);
	if (!hdr || nla_put_u32(skb, 1, 50004) || nla_put_u32(skb, 2, e->pid) ||
	    nla_put_u32(skb, 3, e->ppid) || nla_put_u32(skb, 4, e->uid) ||
	    nla_put(skb, 5, sizeof(e->comm), e->comm) ||
	    nla_put(skb, 6, sizeof(e->after), e->after) ||
	    nla_put(skb, 7, sizeof(e->before), e->before)) {
		nlmsg_free(skb);
		goto drop;
	}
	genlmsg_end(skb, hdr);
	ret = genlmsg_multicast(&family, skb, 0, 0, GFP_KERNEL);
	if (!ret || ret == -ESRCH)
		goto done;
drop:
	atomic64_inc(&dropped);
done:
	atomic_dec(&pending);
	kfree(e);
}

static void rss_exit(void *ignored, struct task_struct *task)
{
	struct rss_entry *e;
	unsigned long flags;

	if (!thread_group_leader(task))
		return;
	spin_lock_irqsave(&table_lock, flags);
	hlist_for_each_entry(e, &table[hash_32(task->tgid, BUCKET_BITS)], node) {
		if (e->tgid != task->tgid || e->birth != task->start_boottime)
			continue;
		hlist_del(&e->node);
		entries--;
		kfree(e);
		break;
	}
	spin_unlock_irqrestore(&table_lock, flags);
}

static void rss_update(void *ignored, struct mm_struct *mm, int member)
{
	struct task_struct *task = current;
	struct hlist_head *head;
	struct rss_event *event;
	struct rss_entry *e;
	unsigned long flags, now;
	u64 sample, threshold, start = 0;
	int i;

	/* Never follow a remote mm owner or retain a task past the callback. */
	if (!mm || mm != task->mm || !thread_group_leader(task) ||
	    (task->flags & (PF_KTHREAD | PF_EXITING)) ||
	    (unsigned int)member >= NR_MM_COUNTERS)
		return;
	if (READ_ONCE(settings[DEBUG_STATS]))
		start = ktime_get_ns();
	head = &table[hash_32(task->tgid, BUCKET_BITS)];
	spin_lock_irqsave(&table_lock, flags);
	hlist_for_each_entry(e, head, node)
		if (e->tgid == task->tgid && e->birth == task->start_boottime)
			goto found;
	if (entries >= MAX_ENTRIES)
		goto drop;
	e = kzalloc(sizeof(*e), GFP_NOWAIT | __GFP_NOWARN);
	if (!e)
		goto drop;
	e->tgid = task->tgid;
	e->birth = task->start_boottime;
	for (i = 0; i < NR_MM_COUNTERS; i++)
		e->pages[i] = percpu_counter_read_positive(&mm->rss_stat[i]);
	hlist_add_head(&e->node, head);
	entries++;
	goto out;
found:
	now = jiffies;
	sample = percpu_counter_read_positive(&mm->rss_stat[member]);
	threshold = DIV_ROUND_UP(READ_ONCE(settings[RSS_KB]), PAGE_SIZE / 1024);
	if (!rss_due(e->pages[member], sample, threshold, now, e->last,
		     msecs_to_jiffies(READ_ONCE(settings[TIME_MS])), e->reported))
		goto out;
	if (!rss_admit(now, &window, &used, READ_ONCE(settings[RATE]),
		       atomic_read(&pending), READ_ONCE(settings[PENDING])))
		goto drop;
	event = kzalloc(sizeof(*event), GFP_NOWAIT | __GFP_NOWARN);
	if (!event)
		goto drop;
	event->pid = e->tgid;
	event->uid = __kuid_val(current_uid());
	rcu_read_lock();
	event->ppid = rcu_dereference(task->real_parent)->tgid;
	rcu_read_unlock();
	/* A zero-filled, bounded snapshot. Do not take task_lock in this probe. */
	strscpy_pad(event->comm, task->comm, sizeof(event->comm));
	if (!strcmp(event->comm, "sh") || !strcmp(event->comm, "dumpsys")) {
		kfree(event);
		goto out;
	}
	for (i = 0; i < NR_MM_COUNTERS; i++) {
		event->before[i] = e->pages[i] << PAGE_SHIFT;
		event->after[i] = (i == member ? sample : e->pages[i]) << PAGE_SHIFT;
	}
	INIT_WORK(&event->work, send_event);
	atomic_inc(&pending);
	if (!queue_work(events, &event->work)) {
		atomic_dec(&pending);
		kfree(event);
		goto drop;
	}
	e->last = now;
	e->reported = true;
	e->pages[member] = sample;
	goto out;
drop:
	atomic64_inc(&dropped);
out:
	spin_unlock_irqrestore(&table_lock, flags);
	if (start) {
		atomic64_add(ktime_get_ns() - start, &total_ns);
		atomic64_inc(&samples);
	}
}

static int set_enabled(bool on)
{
	struct rss_entry *e;
	struct hlist_node *tmp;
	int i, ret;

	lockdep_assert_held(&control_lock);
	if (on == settings[ENABLE])
		return 0;
	if (on) {
		window = jiffies;
		used = 0;
		ret = tracepoint_probe_register(exit_tp, rss_exit, NULL);
		if (ret)
			return ret;
		ret = register_trace_rss_stat(rss_update, NULL);
		if (ret) {
			tracepoint_probe_unregister(exit_tp, rss_exit, NULL);
			tracepoint_synchronize_unregister();
			return ret;
		}
	} else {
		unregister_trace_rss_stat(rss_update, NULL);
		tracepoint_probe_unregister(exit_tp, rss_exit, NULL);
		tracepoint_synchronize_unregister();
		flush_workqueue(events);
		for (i = 0; i < ARRAY_SIZE(table); i++) {
			hlist_for_each_entry_safe(e, tmp, &table[i], node) {
				hlist_del(&e->node);
				kfree(e);
			}
		}
		entries = 0;
	}
	settings[ENABLE] = on;
	return 0;
}

static int show_control(struct seq_file *m, void *v)
{
	unsigned long key = (unsigned long)m->private;
	unsigned long flags;
	unsigned int count, rate;
	u64 n;

	mutex_lock(&control_lock);
	if (key < STATS) {
		seq_printf(m, "%lu\n", settings[key]);
	} else {
		spin_lock_irqsave(&table_lock, flags);
		count = entries;
		rate = used;
		spin_unlock_irqrestore(&table_lock, flags);
		seq_printf(m, "entry_count: %u\nmemory_bytes: %zu\nevents_this_sec: %u\n",
			   count, count * sizeof(struct rss_entry), rate);
		seq_printf(m, "dropped_events: %lld\npending_works: %d\n",
			   atomic64_read(&dropped), atomic_read(&pending));
		n = atomic64_read(&samples);
		if (settings[DEBUG_STATS])
			seq_printf(m, "probe_avg_ns: %llu\n",
				   n ? div64_u64(atomic64_read(&total_ns), n) : 0);
	}
	mutex_unlock(&control_lock);
	return 0;
}

static int open_control(struct inode *inode, struct file *file)
{
	return single_open(file, show_control, pde_data(inode));
}

static ssize_t write_control(struct file *file, const char __user *buf,
			     size_t len, loff_t *pos)
{
	unsigned long key = (unsigned long)pde_data(file_inode(file)), value;
	char data[32];
	int ret;

	if (!capable(CAP_SYS_ADMIN))
		return -EPERM;
	if (!len || len >= sizeof(data))
		return -EINVAL;
	if (copy_from_user(data, buf, len))
		return -EFAULT;
	if (memchr(data, 0, len))
		return -EINVAL;
	data[len] = 0;
	if (kstrtoul(data, 10, &value) || !valid_setting(key, value))
		return -EINVAL;
	mutex_lock(&control_lock);
	ret = 0;
	if (key == ENABLE)
		ret = set_enabled(value);
	else if (key == STATS) {
		atomic64_set(&dropped, 0);
		atomic64_set(&samples, 0);
		atomic64_set(&total_ns, 0);
	} else {
		WRITE_ONCE(settings[key], value);
	}
	mutex_unlock(&control_lock);
	return ret ? ret : (ssize_t)len;
}

static const struct proc_ops ops = {
	.proc_open = open_control,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
	.proc_write = write_control,
};

static void find_exit(struct tracepoint *tp, void *data)
{
	if (!strcmp(tp->name, "sched_process_exit"))
		exit_tp = tp;
}

static int __init monitor_init(void)
{
	int i, ret;

	check_trace_callback_type_sched_process_exit(rss_exit);
	for_each_kernel_tracepoint(find_exit, NULL);
	if (!exit_tp)
		return -ENOENT;
	events = alloc_ordered_workqueue("rss_mon_wq", 0);
	if (!events)
		return -ENOMEM;
	ret = genl_register_family(&family);
	if (ret)
		goto destroy;
	dir = proc_mkdir("rss_monitor", NULL);
	if (!dir)
		goto remove_family;
	/* Publish enable last. No caller can start probes during rollback. */
	for (i = STATS; i >= 0; i--) {
		if (!proc_create_data(controls[i], 0600, dir, &ops, (void *)(long)i)) {
			proc_remove(dir);
			goto remove_family;
		}
	}
	return 0;
remove_family:
	genl_unregister_family(&family);
	ret = -ENOMEM;
destroy:
	destroy_workqueue(events);
	return ret;
}

static void __exit monitor_exit(void)
{
	proc_remove(dir);
	mutex_lock(&control_lock);
	set_enabled(false);
	mutex_unlock(&control_lock);
	genl_unregister_family(&family);
	destroy_workqueue(events);
}
module_init(monitor_init);
module_exit(monitor_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale opt-in RSS change monitor");
