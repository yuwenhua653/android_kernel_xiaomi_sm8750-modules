// SPDX-License-Identifier: GPL-2.0-only
/* Copyright (C) 2021 Xiaomi Inc. */
/* Keep the same complete devfreq type graph as the Xiaomi KGSL ABI. */
#include <linux/module.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/sysfs.h>
#include <linux/sched.h>
#include <linux/timer.h>
#include <linux/time.h>
#include <linux/devfreq.h>
#include <linux/pm_qos.h>
#include <linux/jiffies.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/utsname.h>
#include <linux/moduleparam.h>
#include <linux/uaccess.h>
#include <linux/printk.h>
#include <linux/string.h>
#include <linux/notifier.h>
#include <linux/suspend.h>
#include <linux/fs.h>
#include <linux/hrtimer.h>
#include <linux/workqueue.h>
#include <linux/slab.h>
#include <linux/platform_device.h>
#include <linux/ioctl.h>
#include "perfmgr.h"

#define HISTORY 60
#define SAMPLES 5
#define MAX_STATES 64

static unsigned long frequencies[MAX_STATES];
static int get_df_success;
static unsigned long target_gpu_freq;
static unsigned long gpu_req_min_freq;
static unsigned long deadline;
static DEFINE_SPINLOCK(gpu_lock);
static struct {
	u64 frame;
	u64 duration;
} history[HISTORY];
static u64 start_ns, active_frame;
static unsigned int cursor;
static int owner;
static unsigned long observed;

int (*perfmgr_notify_gpu_freq_fp)(bool need_update);
EXPORT_SYMBOL(perfmgr_notify_gpu_freq_fp);

void perf_gpu_reset(void)
{
	unsigned long flags;

	start_ns = 0;
	owner = 0;
	spin_lock_irqsave(&gpu_lock, flags);
	WRITE_ONCE(target_gpu_freq, 0);
	deadline = jiffies;
	spin_unlock_irqrestore(&gpu_lock, flags);
}

static void toggle_gpu(int enabled)
{
	if (!enabled)
		perf_gpu_reset();
}

static void reset_gpu(int reset)
{
	if (reset)
		perf_gpu_reset();
}

PERF_CONTROL(gpu_iffm_enable, 0, 0, 1, toggle_gpu);
PERF_INT(gpufreq_timeout_ms, 1500, 1, 5000);
PERF_CONTROL(set_freq_direct, 1, 0, 1, toggle_gpu);
PERF_CONTROL(gpu_reset_freq, 0, 0, 1, reset_gpu);
PERF_INT(rescue_time_60, 16000000, 0, 1000000000);
PERF_INT(release_time_60, 0, 0, 1000000000);
PERF_INT(unit_rescue_time_60, 0, 0, 1000000000);
PERF_INT(unit_release_time_60, 10500000, 0, 1000000000);
PERF_INT(debug_mask_gpu, 0, 0, 7);
static const struct kernel_param_ops count_ops = { .get = param_get_int };
static const struct kernel_param_ops target_ops = { .get = param_get_ulong };

module_param_cb(get_df_success, &count_ops, &get_df_success, 0444);
__MODULE_PARM_TYPE(get_df_success, "int");
module_param_cb(target_gpu_freq, &target_ops, &target_gpu_freq, 0444);
__MODULE_PARM_TYPE(target_gpu_freq, "ulong");
module_param(gpu_req_min_freq, ulong, 0644);

/* No retained pointer into KGSL or devfreq after this callback. */
void get_perfmgr_devfreq(struct devfreq *df)
{
	unsigned long flags;
	unsigned int n = 0;

	if (!IS_ERR_OR_NULL(df) && df->profile && df->profile->freq_table &&
	    df->profile->max_state <= MAX_STATES)
		n = df->profile->max_state;
	spin_lock_irqsave(&gpu_lock, flags);
	if (n)
		memcpy(frequencies, df->profile->freq_table, sizeof(frequencies[0]) * n);
	WRITE_ONCE(get_df_success, n);
	WRITE_ONCE(target_gpu_freq, 0);
	observed = 0;
	spin_unlock_irqrestore(&gpu_lock, flags);
}
EXPORT_SYMBOL(get_perfmgr_devfreq);

/* Only reduce a proposed target. Preserve prior limits and other hooks. */
int perfmgr_get_gpu_hook(unsigned long *freq, bool *check_return)
{
	unsigned long flags;
	int ret = -EAGAIN;

	if (!freq || !check_return)
		return -EINVAL;
	spin_lock_irqsave(&gpu_lock, flags);
	observed = *freq;
	if (time_after_eq(jiffies, deadline))
		WRITE_ONCE(target_gpu_freq, 0);
	if (!*check_return && READ_ONCE(perf_online) && READ_ONCE(gpu_iffm_enable) &&
	    READ_ONCE(set_freq_direct) && target_gpu_freq && target_gpu_freq < *freq &&
	    target_gpu_freq >= READ_ONCE(gpu_req_min_freq)) {
		*freq = target_gpu_freq;
		*check_return = true;
		ret = 0;
	}
	spin_unlock_irqrestore(&gpu_lock, flags);
	return ret;
}
EXPORT_SYMBOL(perfmgr_get_gpu_hook);

int perf_gpu_event(const struct _BUFFER_PACKAGE *msg, int fps)
{
	unsigned long flags, next = 0;
	u64 now = ktime_get_ns(), duration, average = 0;
	unsigned int n, i;

	if (!gpu_iffm_enable)
		return -EAGAIN;
	if (msg->start) {
		active_frame = msg->frame_id;
		owner = msg->pid;
		start_ns = now;
		return 0;
	}
	if (!start_ns || msg->pid != owner || active_frame != msg->frame_id)
		return -EINVAL;
	duration = now - start_ns;
	start_ns = 0;
	if (duration > NSEC_PER_SEC)
		return -ERANGE;
	history[cursor % HISTORY].frame = active_frame;
	history[cursor % HISTORY].duration = duration;
	cursor++;
	n = min_t(unsigned int, cursor, SAMPLES);
	if (!n)
		return 0;
	for (i = 0; i < n; i++)
		average += history[(cursor - i - 1) % HISTORY].duration;
	average /= n;
	if (debug_mask_gpu)
		pr_debug("perfmgr: GPU frame %llu completed in %llu ns\n", active_frame, duration);

	spin_lock_irqsave(&gpu_lock, flags);
	if (fps == 60 && set_freq_direct &&
	    (!rescue_time_60 || duration <= rescue_time_60) &&
	    (!unit_rescue_time_60 || average <= unit_rescue_time_60) &&
	    ((release_time_60 && duration <= release_time_60) ||
	     (unit_release_time_60 && average <= unit_release_time_60))) {
		for (i = 0; i < get_df_success; i++)
			if (frequencies[i] < observed && frequencies[i] > next &&
			    frequencies[i] >= READ_ONCE(gpu_req_min_freq))
				next = frequencies[i];
	}
	WRITE_ONCE(target_gpu_freq, next);
	deadline = jiffies + msecs_to_jiffies(gpufreq_timeout_ms);
	spin_unlock_irqrestore(&gpu_lock, flags);
	return 0;
}

int perf_gpu_show(struct seq_file *m, void *v)
{
	unsigned int i, n;

	mutex_lock(&perf_lock);
	n = min_t(unsigned int, cursor, HISTORY);
	seq_puts(m, "gpu load history\n");
	for (i = 0; i < n; i++) {
		unsigned int j = (cursor - n + i) % HISTORY;

		seq_printf(m, "frame %llu gpu completion time %llu us\n",
			   history[j].frame, history[j].duration / NSEC_PER_USEC);
	}
	mutex_unlock(&perf_lock);
	return 0;
}

void perf_gpu_stop(void)
{
	perf_gpu_reset();
	get_perfmgr_devfreq(NULL);
}
