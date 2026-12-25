// SPDX-License-Identifier: GPL-2.0-only
/* Keep the same high-priority kblockd worker pool for work-item serialization. */
#include <linux/blk-mq.h>
#include <linux/capability.h>
#include <linux/proc_fs.h>
#include <linux/topology.h>
#include <trace/hooks/blk.h>
#include "os4.h"

static bool enabled;
static struct proc_dir_entry *control;

static ssize_t read_control(struct file *file, char __user *buf, size_t n, loff_t *pos)
{
	const char *state = READ_ONCE(enabled) ? "1\n" : "0\n";

	return simple_read_from_buffer(buf, n, pos, state, 2);
}

static ssize_t write_control(struct file *file, const char __user *buf, size_t n, loff_t *pos)
{
	bool requested;
	int ret;

	if (!capable(CAP_SYS_NICE))
		return -EPERM;
	if (!n || n > 6)
		return -EINVAL;
	ret = kstrtobool_from_user(buf, n, &requested);
	if (ret)
		return ret;
	WRITE_ONCE(enabled, requested);
	return n;
}

static const struct proc_ops control_ops = {
	.proc_read = read_control,
	.proc_write = write_control,
	.proc_lseek = default_llseek,
};

static void place_work(int cpu, const struct cpumask *allowed, struct delayed_work *work,
		       unsigned long delay, bool *skip)
{
	unsigned int candidate, best, original;
	unsigned long capacity;
	u32 tier;

	if (!READ_ONCE(enabled) || !skip || *skip || delay || !in_task())
		return;
	tier = get_task_qos_lvl(current);
	if (!os4_fast_io(true, *skip, delay, in_task(), tier))
		return;

	original = cpu >= 0 && cpu < nr_cpu_ids ? cpu : raw_smp_processor_id();
	best = original;
	capacity = arch_scale_cpu_capacity(best);
	for_each_cpu_and(candidate, allowed, cpu_active_mask) {
		unsigned long score = arch_scale_cpu_capacity(candidate);

		if (score > capacity) {
			capacity = score;
			best = candidate;
		}
	}
	if (best == original)
		return;
	/* mod_delayed_work returns prior pending status, not success/failure. */
	kblockd_mod_delayed_work_on(best, work, 0);
	*skip = true;
}

static void place_dispatch(void *unused, int cpu, struct blk_mq_hw_ctx *hctx,
			   unsigned long delay, bool *skip)
{
	place_work(cpu, hctx->cpumask, &hctx->run_work, delay, skip);
}

static void place_requeue(void *unused, struct request_queue *q,
			  unsigned long delay, bool *skip)
{
	place_work(WORK_CPU_UNBOUND, cpu_active_mask, &q->requeue_work, delay, skip);
}

static int __init priority_start(void)
{
	int ret;

	ret = register_trace_android_vh_blk_mq_delay_run_hw_queue(place_dispatch, NULL);
	if (ret)
		return ret;
	ret = register_trace_android_vh_blk_mq_kick_requeue_list(place_requeue, NULL);
	if (ret)
		goto undo_dispatch;
	control = proc_create("mikblockd_enable", 0600, NULL, &control_ops);
	if (control)
		return 0;
	ret = -ENOMEM;
	unregister_trace_android_vh_blk_mq_kick_requeue_list(place_requeue, NULL);
undo_dispatch:
	unregister_trace_android_vh_blk_mq_delay_run_hw_queue(place_dispatch, NULL);
	tracepoint_synchronize_unregister();
	return ret;
}

static void __exit priority_stop(void)
{
	proc_remove(control);
	WRITE_ONCE(enabled, false);
	unregister_trace_android_vh_blk_mq_kick_requeue_list(place_requeue, NULL);
	unregister_trace_android_vh_blk_mq_delay_run_hw_queue(place_dispatch, NULL);
	tracepoint_synchronize_unregister();
}
module_init(priority_start);
module_exit(priority_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale QoS-aware high-priority kblockd CPU selection");
