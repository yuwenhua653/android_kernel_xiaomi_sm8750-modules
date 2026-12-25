// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale AOSP memory pressure and manual reclaim candidate.
 * Control names, units and defaults follow the public GPL-2.0 reconstruction
 * by klarnet2009 (dada-closed-modules, reconstructed/mi_perf_memory).
 * Use only public APIs and leave all kernel reclaim decisions intact.
 */
#include <linux/capability.h>
#include <linux/kobject.h>
#include <linux/ktime.h>
#include <linux/memcontrol.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/poll.h>
#include <linux/proc_fs.h>
#include <linux/sched/signal.h>
#include <linux/seq_file.h>
#include <linux/swap.h>
#include <linux/sysfs.h>
#include <linux/vmstat.h>
#include <trace/hooks/vmscan.h>

#include "mpm_policy.h"

static DEFINE_MUTEX(control_lock);
static DECLARE_WAIT_QUEUE_HEAD(pressure_wait);
static struct kobject *low_kobj, *reclaim_kobj;
static struct proc_dir_entry *pressure_proc;
static struct mpm_limits limits = { 0x60000, 0x80000, 0x60000, 0x6cccc };
static unsigned int watermark_mb = 200, notify_ms = 100, interval_ms = 100;
static unsigned int last_event, low_enabled, reclaim_enabled, interrupted;
static bool online;
static u64 next_request;
static unsigned long reclaimed, attempts;
static atomic64_t next_notice = ATOMIC64_INIT(0);
static atomic64_t slowpaths, notices, scan_samples, slab_samples;
static atomic_t pending = ATOMIC_INIT(0);
static struct task_struct *requester;

/* Reclaim callbacks never take control_lock or alter a shared hook result.
 * requester is compared by identity only while the synchronous caller lives.
 */
static void count_scan(void *unused, enum scan_balance *type)
{
	if (READ_ONCE(requester) == current)
		atomic64_inc(&scan_samples);
}

static void count_slab(void *unused, gfp_t mask, int nid, struct mem_cgroup *memcg,
		       int priority, bool *bypass)
{
	if (READ_ONCE(requester) == current)
		atomic64_inc(&slab_samples);
}

static void pressure_sample(void *unused, bool *bypass)
{
	u64 now, next, then;

	if (!READ_ONCE(online) || !READ_ONCE(low_enabled) || *bypass)
		return;
	atomic64_inc(&slowpaths);
	if (global_zone_page_state(NR_FREE_PAGES) >=
	    READ_ONCE(watermark_mb) * MPM_PAGES_PER_MB)
		return;
	now = ktime_get_ns();
	next = atomic64_read(&next_notice);
	then = now + READ_ONCE(notify_ms) * NSEC_PER_MSEC;
	if (now < next || atomic64_cmpxchg(&next_notice, next, then) != next)
		return;
	atomic64_inc(&notices);
	/* Coalesce bursts into one readiness indication. No task is killed. */
	if (!atomic_xchg(&pending, 1))
		wake_up_interruptible_poll(&pressure_wait, EPOLLIN | EPOLLRDNORM);
}

static int pressure_show(struct seq_file *seq, void *v)
{
	seq_printf(seq, "%d\n", atomic_xchg(&pending, 0));
	return 0;
}

static int pressure_open(struct inode *inode, struct file *file)
{
	int ret;

	/* Keep poll's wait queue alive through file release, including epoll. */
	if (!READ_ONCE(online) || !try_module_get(THIS_MODULE))
		return -ENODEV;
	ret = single_open(file, pressure_show, NULL);
	if (ret)
		module_put(THIS_MODULE);
	return ret;
}

static int pressure_release(struct inode *inode, struct file *file)
{
	int ret = single_release(inode, file);

	module_put(THIS_MODULE);
	return ret;
}

static __poll_t pressure_poll(struct file *file, poll_table *wait)
{
	poll_wait(file, &pressure_wait, wait);
	return atomic_read(&pending) ? EPOLLIN | EPOLLRDNORM : 0;
}

static const struct proc_ops pressure_ops = {
	.proc_open = pressure_open,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_release = pressure_release,
	.proc_poll = pressure_poll,
};

static int mpm_reclaim_pages(unsigned int request)
{
	unsigned long file, anon, nr, done = 0;
	unsigned int target, batch, i;
	u64 start;
	int ret;

	ret = mpm_target(request, &target);
	if (ret)
		return ret;
	if (!mutex_trylock(&control_lock))
		return -EBUSY;
	ret = -EACCES;
	if (!READ_ONCE(online) || reclaim_enabled != MPM_MANUAL)
		goto out;
	ret = -ENODEV;
	if (!root_mem_cgroup)
		goto out;
	start = ktime_get_ns();
	ret = -EAGAIN;
	if (start < next_request)
		goto out;
	next_request = start + (u64)interval_ms * NSEC_PER_MSEC;
	last_event = request;
	attempts++;
	for (i = 0; i < MPM_MAX_BATCHES && done < target; i++) {
		if (!READ_ONCE(online) || READ_ONCE(interrupted) || signal_pending(current)) {
			ret = -EINTR;
			break;
		}
		if (ktime_get_ns() - start >= MPM_TIMEOUT_MS * NSEC_PER_MSEC)
			break;
		file = global_node_page_state(NR_INACTIVE_FILE) +
			global_node_page_state(NR_ACTIVE_FILE);
		anon = global_node_page_state(NR_INACTIVE_ANON) +
			global_node_page_state(NR_ACTIVE_ANON);
		batch = mpm_batch(&limits, request, file, anon, target - done);
		if (!batch)
			break;
		WRITE_ONCE(requester, current);
		nr = try_to_free_mem_cgroup_pages(root_mem_cgroup, batch, GFP_KERNEL,
						  MEMCG_RECLAIM_PROACTIVE);
		WRITE_ONCE(requester, NULL);
		done += nr;
		if (nr < batch / 2)
			break;
	}
	reclaimed += done;
	if (done)
		ret = 0;
out:
	mutex_unlock(&control_lock);
	return ret;
}

enum control {
	LOW_ENABLE, LOW_PARAMS, RECLAIM_ENABLE, EVENT, INTERRUPT, RECLAIM_PARAMS,
};

struct mpm_attr {
	struct kobj_attribute attr;
	enum control id;
};

static ssize_t control_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	enum control id = container_of(attr, struct mpm_attr, attr)->id;
	ssize_t n;

	mutex_lock(&control_lock);
	switch (id) {
	case LOW_ENABLE:
		n = sysfs_emit(buf, "enable %u\n", low_enabled);
		break;
	case RECLAIM_ENABLE:
		n = sysfs_emit(buf, "enable %u\n", reclaim_enabled);
		break;
	case EVENT:
		n = sysfs_emit(buf, "event %u\n", last_event);
		break;
	case INTERRUPT:
		n = sysfs_emit(buf, "event %u\n", READ_ONCE(interrupted));
		break;
	case LOW_PARAMS:
		n = sysfs_emit(buf,
			"wakeup_reclaim_count %lu\nwakeup_kill_count 0\n"
			"wakeup_throttle_count %lld\nwakeup_slowpath_count %lld\n"
			"interval_kill_time %u\ninterval_reclaim_time %u\nreclaim_wmark %u\n",
			attempts, atomic64_read(&notices), atomic64_read(&slowpaths),
			notify_ms, interval_ms, watermark_mb);
		break;
	case RECLAIM_PARAMS:
		n = sysfs_emit(buf,
			"file_down_threshold %u\nfile_up_threshold %u\n"
			"anon_down_threshold %u\nanon_up_threshold %u\n"
			"total_nr_reclaim %lu\ntotal_reclaim_times %lu\n"
			"rescue_throttle_count 0\nscan_samples %lld\nslab_samples %lld\n",
			limits.file_low, limits.file_high, limits.anon_low, limits.anon_high,
			reclaimed, attempts, atomic64_read(&scan_samples), atomic64_read(&slab_samples));
		break;
	default:
		n = -EINVAL;
	}
	mutex_unlock(&control_lock);
	return n;
}

static ssize_t control_store(struct kobject *kobj, struct kobj_attribute *attr,
			     const char *buf, size_t len)
{
	enum control id = container_of(attr, struct mpm_attr, attr)->id;
	unsigned int v[4], fields = id == LOW_PARAMS ? 3 : id == RECLAIM_PARAMS ? 4 : 1;
	struct mpm_limits proposed;
	int ret;

	if (!READ_ONCE(online))
		return -ENODEV;
	if (!capable(CAP_SYS_ADMIN))
		return -EPERM;
	ret = mpm_parse(buf, len, v, fields);
	if (ret)
		return ret;
	if (id == INTERRUPT) {
		if (v[0] > 1)
			return -EINVAL;
		WRITE_ONCE(interrupted, v[0]);
		return len;
	}
	if (id == EVENT) {
		ret = mpm_reclaim_pages(v[0]);
		if (ret)
			return ret;
		return len;
	}
	mutex_lock(&control_lock);
	switch (id) {
	case LOW_ENABLE:
		if (v[0] > 1)
			ret = -EINVAL;
		else
			WRITE_ONCE(low_enabled, v[0]);
		break;
	case RECLAIM_ENABLE:
		if (v[0] != 0 && v[0] != MPM_MANUAL)
			ret = -EOPNOTSUPP;
		else
			reclaim_enabled = v[0];
		break;
	case LOW_PARAMS:
		if (!v[0] || v[0] > 4096 || v[1] < 100 || v[1] > 60000 ||
		    v[2] < 100 || v[2] > 60000) {
			ret = -ERANGE;
			break;
		}
		WRITE_ONCE(watermark_mb, v[0]);
		WRITE_ONCE(notify_ms, v[1]);
		interval_ms = v[2];
		break;
	case RECLAIM_PARAMS:
		proposed = (struct mpm_limits){ v[0], v[1], v[2], v[3] };
		if (mpm_valid(&proposed, totalram_pages()))
			limits = proposed;
		else
			ret = -ERANGE;
		break;
	default:
		ret = -EINVAL;
	}
	mutex_unlock(&control_lock);
	if (ret)
		return ret;
	return len;
}

#define MPM_ATTR(_name, _id) \
	static struct mpm_attr _name = { \
		.attr = __ATTR(_name, 0600, control_show, control_store), .id = _id, \
	}
MPM_ATTR(low_free_enable, LOW_ENABLE);
MPM_ATTR(low_free_parm, LOW_PARAMS);
MPM_ATTR(greclaim_enable, RECLAIM_ENABLE);
MPM_ATTR(event, EVENT);
MPM_ATTR(madvise_interrupt, INTERRUPT);
MPM_ATTR(greclaim_parm, RECLAIM_PARAMS);

static struct attribute *low_attrs[] = {
	&low_free_enable.attr.attr, &low_free_parm.attr.attr, NULL,
};
static const struct attribute_group low_group = { .attrs = low_attrs };
static struct attribute *reclaim_attrs[] = {
	&greclaim_enable.attr.attr, &event.attr.attr, &madvise_interrupt.attr.attr,
	&greclaim_parm.attr.attr, NULL,
};
static const struct attribute_group reclaim_group = { .attrs = reclaim_attrs };

static int __init mpm_init(void)
{
	int ret;

	BUILD_BUG_ON(PAGE_SHIFT != 12);
	low_kobj = kobject_create_and_add("low_free", kernel_kobj);
	if (!low_kobj)
		return -ENOMEM;
	ret = sysfs_create_group(low_kobj, &low_group);
	if (ret)
		goto put_low;
	reclaim_kobj = kobject_create_and_add("mi_reclaim", kernel_kobj);
	if (!reclaim_kobj) {
		ret = -ENOMEM;
		goto remove_low;
	}
	ret = sysfs_create_group(reclaim_kobj, &reclaim_group);
	if (ret)
		goto put_reclaim;
	ret = register_trace_android_vh_tune_scan_type(count_scan, NULL);
	if (ret)
		goto remove_reclaim;
	ret = register_trace_android_vh_shrink_slab_bypass(count_slab, NULL);
	if (ret)
		goto remove_scan;
	ret = register_trace_android_vh_throttle_direct_reclaim_bypass(pressure_sample, NULL);
	if (ret)
		goto remove_slab;
	pressure_proc = proc_create("lowmemorykiller", 0400, NULL, &pressure_ops);
	if (!pressure_proc) {
		ret = -ENOMEM;
		goto remove_pressure;
	}
	WRITE_ONCE(online, true);
	return 0;

remove_pressure:
	unregister_trace_android_vh_throttle_direct_reclaim_bypass(pressure_sample, NULL);
remove_slab:
	unregister_trace_android_vh_shrink_slab_bypass(count_slab, NULL);
remove_scan:
	unregister_trace_android_vh_tune_scan_type(count_scan, NULL);
	tracepoint_synchronize_unregister();
remove_reclaim:
	sysfs_remove_group(reclaim_kobj, &reclaim_group);
put_reclaim:
	kobject_put(reclaim_kobj);
remove_low:
	sysfs_remove_group(low_kobj, &low_group);
put_low:
	kobject_put(low_kobj);
	return ret;
}

static void __exit mpm_exit(void)
{
	WRITE_ONCE(online, false);
	proc_remove(pressure_proc);
	sysfs_remove_group(reclaim_kobj, &reclaim_group);
	sysfs_remove_group(low_kobj, &low_group);
	unregister_trace_android_vh_throttle_direct_reclaim_bypass(pressure_sample, NULL);
	unregister_trace_android_vh_shrink_slab_bypass(count_slab, NULL);
	unregister_trace_android_vh_tune_scan_type(count_scan, NULL);
	tracepoint_synchronize_unregister();
	kobject_put(reclaim_kobj);
	kobject_put(low_kobj);
}

module_init(mpm_init);
module_exit(mpm_exit);
MODULE_DESCRIPTION("Annibale AOSP low-memory notices and bounded manual reclaim");
MODULE_LICENSE("GPL v2");
