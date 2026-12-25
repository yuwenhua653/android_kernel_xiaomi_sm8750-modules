// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale Binder pressure diagnostics. Opt-in, aggregate, observation only.
 * Built for the matching Android 6.6 Binder internals.
 */
#include <linux/capability.h>
#include <linux/cred.h>
#include <linux/irq_work.h>
#include <linux/module.h>
#include <linux/poll.h>
#include <linux/proc_fs.h>
#include <linux/sched.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/uaccess.h>
#include <trace/hooks/binder.h>
#include "binder_internal.h"

#define SYSTEM_UID 1000

struct pressure_stats {
	u64 samples;
	u64 pending;
	u64 low_samples;
	u64 low_entries;
	u64 generation;
	bool low;
};

struct pressure_reader {
	u64 seen;
};

static struct proc_dir_entry *entry;
static DEFINE_MUTEX(control_lock);
static bool enabled;
static DEFINE_SPINLOCK(stats_lock);
static struct pressure_stats stats;
static atomic64_t skipped = ATOMIC64_INIT(0);
static DECLARE_WAIT_QUEUE_HEAD(events);

static void notify_pressure(struct irq_work *work)
{
	wake_up_interruptible_poll(&events, EPOLLIN | EPOLLRDNORM);
}

static DEFINE_IRQ_WORK(notify, notify_pressure);

/*
 * binder_proc_transaction() holds the node and destination inner locks.
 * Binder retains the leader and open credentials for the proc's lifetime.
 * Never wait for another lock, follow a transaction, or retain a pointer.
 */
static void sample_async(void *data, struct binder_proc *proc,
			 struct binder_transaction *txn, struct task_struct *thread,
			 bool pending_async, bool sync)
{
	struct task_struct *leader;
	size_t size, available;
	bool target, low, changed;

	if (sync || !proc || !proc->cred || !uid_eq(proc->cred->euid, KUIDT_INIT(SYSTEM_UID)))
		return;

	leader = proc->tsk;
	if (!leader || !spin_trylock(&leader->alloc_lock))
		goto skip;
	target = !strncmp(leader->comm, "system_server", TASK_COMM_LEN);
	spin_unlock(&leader->alloc_lock);
	if (!target)
		return;

	if (!spin_trylock(&proc->alloc.lock))
		goto skip;
	size = proc->alloc.buffer_size;
	available = proc->alloc.free_async_space;
	spin_unlock(&proc->alloc.lock);
	if (!size || available > size / 2)
		goto skip;

	/* Same low-water boundary as debug_low_async_space_locked(). */
	low = available < size / 10;
	if (!spin_trylock(&stats_lock))
		goto skip;
	stats.samples++;
	stats.pending += pending_async;
	stats.low_samples += low;
	changed = low != stats.low;
	if (changed) {
		stats.low = low;
		stats.low_entries += low;
		stats.generation++;
	}
	spin_unlock(&stats_lock);
	if (changed)
		irq_work_queue(&notify);
	return;
skip:
	atomic64_inc(&skipped);
}

static int set_monitor(bool on)
{
	int ret = 0;

	mutex_lock(&control_lock);
	if (enabled == on)
		goto out;
	if (on) {
		ret = register_trace_android_vh_binder_proc_transaction_finish(sample_async, NULL);
		if (ret)
			goto out;
	} else {
		unregister_trace_android_vh_binder_proc_transaction_finish(sample_async, NULL);
		tracepoint_synchronize_unregister();
		irq_work_sync(&notify);
	}
	enabled = on;
	spin_lock(&stats_lock);
	if (!on)
		stats.low = false;
	stats.generation++;
	spin_unlock(&stats_lock);
	wake_up_interruptible_poll(&events, EPOLLIN | EPOLLRDNORM);
out:
	mutex_unlock(&control_lock);
	return ret;
}

static ssize_t pressure_write(struct file *file, const char __user *buf,
			      size_t count, loff_t *pos)
{
	char cmd[2];
	int ret;

	if (!capable(CAP_SYS_ADMIN))
		return -EPERM;
	if (!count || count > sizeof(cmd))
		return -EINVAL;
	if (copy_from_user(cmd, buf, count))
		return -EFAULT;
	if ((count == 2 && cmd[1] != '\n') || (cmd[0] != '0' && cmd[0] != '1'))
		return -EINVAL;
	ret = set_monitor(cmd[0] == '1');
	return ret ? ret : (ssize_t)count;
}

static int pressure_show(struct seq_file *seq, void *unused)
{
	struct pressure_reader *reader = seq->private;
	struct pressure_stats snapshot;
	bool active;

	mutex_lock(&control_lock);
	active = enabled;
	spin_lock(&stats_lock);
	snapshot = stats;
	reader->seen = snapshot.generation;
	spin_unlock(&stats_lock);
	mutex_unlock(&control_lock);
	seq_printf(seq, "enabled %u\nasync_samples %llu\npending_samples %llu\n",
		   active, snapshot.samples, snapshot.pending);
	seq_printf(seq, "low_samples %llu\nlow_entries %llu\nlast_low %u\nskipped %lld\n",
		   snapshot.low_samples, snapshot.low_entries, snapshot.low,
		   atomic64_read(&skipped));
	return 0;
}

static __poll_t pressure_poll(struct file *file, poll_table *wait)
{
	struct seq_file *seq = file->private_data;
	struct pressure_reader *reader = seq->private;
	bool changed;

	poll_wait(file, &events, wait);
	spin_lock(&stats_lock);
	changed = reader->seen != stats.generation;
	spin_unlock(&stats_lock);
	return changed ? EPOLLIN | EPOLLRDNORM : 0;
}

static int pressure_open(struct inode *inode, struct file *file)
{
	struct pressure_reader *reader;
	int ret;

	/* The static waitqueue must outlive every poll/epoll registration. */
	if (!try_module_get(THIS_MODULE))
		return -ENODEV;
	reader = kzalloc(sizeof(*reader), GFP_KERNEL);
	if (!reader) {
		module_put(THIS_MODULE);
		return -ENOMEM;
	}
	spin_lock(&stats_lock);
	reader->seen = stats.generation;
	spin_unlock(&stats_lock);
	ret = single_open(file, pressure_show, reader);
	if (ret) {
		kfree(reader);
		module_put(THIS_MODULE);
	}
	return ret;
}

static int pressure_release(struct inode *inode, struct file *file)
{
	struct seq_file *seq = file->private_data;
	struct pressure_reader *reader = seq->private;
	int ret = single_release(inode, file);

	kfree(reader);
	module_put(THIS_MODULE);
	return ret;
}

static const struct proc_ops pressure_ops = {
	.proc_open = pressure_open,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_write = pressure_write,
	.proc_poll = pressure_poll,
	.proc_release = pressure_release,
};

static int __init pressure_init(void)
{
	entry = proc_create("mi_bindermeminfo", 0600, NULL, &pressure_ops);
	return entry ? 0 : -ENOMEM;
}

static void __exit pressure_exit(void)
{
	proc_remove(entry);
	set_monitor(false);
}

module_init(pressure_init);
module_exit(pressure_exit);
MODULE_DESCRIPTION("Annibale opt-in Binder asynchronous pressure counters");
MODULE_LICENSE("GPL v2");
