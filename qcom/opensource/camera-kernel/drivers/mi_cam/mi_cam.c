// SPDX-License-Identifier: GPL-2.0-only
/*
 * Xiaomi camera WALT cycle calibration, adapted from xiaomi-onyx-dev's
 * android_kernel_xiaomi_sm8735-modules at 556221b539c13b830ff2b8b1600b3dd54be3c9d8.
 * Copyright (c) 2017-2019, The Linux Foundation. All rights reserved.
 */
#include <linux/device.h>
#include <linux/err.h>
#include <linux/fs.h>
#include <linux/jiffies.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/sched/mi_cam.h>
#include <linux/spinlock.h>
#include <linux/sysfs.h>
#include <linux/timer.h>
#include <asm/cputype.h>
#include <asm/sysreg.h>
#include "mi_cam.h"
#define CREATE_TRACE_POINTS
#include "mi_cam_trace.h"

static unsigned int cpu_param;
module_param(cpu_param, uint, 0644);
static unsigned int mem_stall_pct_max = 60;
static unsigned int mem_stall_delta_mult = 1000;
static bool cam_cpubg_pressure_enable;
static int cam_cpubg_target_load_thresh = CAM_CPUBG_DEFAULT_TL_THRESH;
static unsigned long cam_cpubg_max_freq = CAM_CPUBG_DEFAULT_MAX_FREQ;

DEFINE_PER_CPU(struct micam_amu_data, micam_amu_data);
EXPORT_PER_CPU_SYMBOL_GPL(micam_amu_data);

struct micam_cpu_state {
	raw_spinlock_t lock;
	bool checked_amu;
	bool has_amu;
	bool baseline;
};

static DEFINE_PER_CPU(struct micam_cpu_state, micam_state);
static DEFINE_MUTEX(micam_control_lock);
static struct timer_list micam_watchdog;
static bool micam_enabled;
static bool micam_online;
static struct class *micam_class;
static int micam_major;

/* All writers run on the CPU whose counters are sampled. */
static void micam_sample(struct micam_amu_data *data, struct micam_cpu_state *state,
			 u64 stamp, u64 stalls, u64 cycles, bool enabled)
{
	if (enabled && state->baseline && data->last_update == stamp)
		return;

	if (enabled && state->baseline && cycles && stalls) {
		/* Unsigned subtraction also accounts for counter rollover. */
		data->mem_stall_delta = stalls - data->mem_stall;
		data->amu_cyc_delta = cycles - data->amu_cyc;
		trace_camsched_read_amu_counter(data->cpu, stalls, cycles,
						data->mem_stall_delta, data->amu_cyc_delta,
						data->last_update);
	} else {
		data->mem_stall_delta = 0;
		data->amu_cyc_delta = 0;
	}
	state->baseline = cycles && stalls;
	data->mem_stall = stalls;
	data->amu_cyc = cycles;
	data->last_update = stamp;
}

static u64 micam_scale_cycles(u64 raw, u64 stalls, u64 cycles, unsigned int multiplier,
			      unsigned int maximum, u64 *percent)
{
	*percent = 0;
	if (!cycles || stalls >= cycles)
		return raw;
	/* stalls < cycles guarantees the quotient fits in the input multiplier. */
	*percent = min_t(u64, mul_u64_u64_div_u64(stalls, multiplier, cycles), maximum);
	return raw - mult_frac(raw, *percent, 100U);
}

static u64 micam_calibrate_cpu_cycles(u64 wallclock, int cpu, u64 raw)
{
	struct micam_amu_data *data;
	struct micam_cpu_state *state;
	u64 stalls, cycles, percent, result;
	unsigned long flags;
	int local = raw_smp_processor_id();
	bool enabled = READ_ONCE(micam_enabled);

	data = &per_cpu(micam_amu_data, local);
	state = &per_cpu(micam_state, local);
	raw_spin_lock_irqsave(&state->lock, flags);
	if (!state->checked_amu) {
		/* AMU may be present on only a subset of a system's CPUs. */
		state->has_amu = IS_ENABLED(CONFIG_ARM64_AMU_EXTN) &&
			((read_cpuid(ID_AA64PFR0_EL1) >> ID_AA64PFR0_EL1_AMU_SHIFT) & 0xf);
		state->checked_amu = true;
	}
	if (state->has_amu && (!enabled || !state->baseline || data->last_update != wallclock))
		micam_sample(data, state, wallclock, read_sysreg_s(SYS_AMEVCNTR0_MEM_STALL),
			     read_sysreg_s(SYS_AMEVCNTR0_CORE_EL0), enabled);
	stalls = data->mem_stall_delta;
	cycles = data->amu_cyc_delta;
	raw_spin_unlock_irqrestore(&state->lock, flags);
	if (!enabled || (unsigned int)cpu >= nr_cpu_ids || !cpu_possible(cpu))
		return raw;

	/* WALT can account a remote rq. Snapshot the matching counter pair. */
	if (cpu != local) {
		data = &per_cpu(micam_amu_data, cpu);
		state = &per_cpu(micam_state, cpu);
		raw_spin_lock_irqsave(&state->lock, flags);
		stalls = data->mem_stall_delta;
		cycles = data->amu_cyc_delta;
		raw_spin_unlock_irqrestore(&state->lock, flags);
	}
	result = micam_scale_cycles(raw, stalls, cycles, READ_ONCE(mem_stall_delta_mult),
				   READ_ONCE(mem_stall_pct_max), &percent);
	trace_camsched_calibrate_cpu_cycles(stalls >= cycles ? 3 : result < raw ? 1 : 2,
					    cpu, result, raw, cycles, stalls, percent);
	return result;
}

static void micam_expire(struct timer_list *timer)
{
	WRITE_ONCE(micam_enabled, false);
}

static ssize_t cam_memstall_max_pct_show(struct device *dev,
					 struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", READ_ONCE(mem_stall_pct_max));
}

static ssize_t cam_memstall_max_pct_store(struct device *dev, struct device_attribute *attr,
					  const char *buf, size_t count)
{
	unsigned int val;
	int ret = kstrtouint(buf, 10, &val);

	if (ret)
		return ret;
	if (val > 100)
		return -ERANGE;
	WRITE_ONCE(mem_stall_pct_max, val);
	return count;
}
static DEVICE_ATTR_RW(cam_memstall_max_pct);

static ssize_t cam_memstall_mult_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", READ_ONCE(mem_stall_delta_mult));
}

static ssize_t cam_memstall_mult_store(struct device *dev, struct device_attribute *attr,
				       const char *buf, size_t count)
{
	int val;
	int ret = kstrtoint(buf, 10, &val);

	if (ret)
		return ret;
	if (val < 0)
		return -ERANGE;
	WRITE_ONCE(mem_stall_delta_mult, val);
	return count;
}
static DEVICE_ATTR_RW(cam_memstall_mult);

static ssize_t cam_cpubg_pressure_enable_show(struct device *dev, struct device_attribute *attr,
					      char *buf)
{
	return sysfs_emit(buf, "%d\n", READ_ONCE(cam_cpubg_pressure_enable));
}

static ssize_t cam_cpubg_pressure_enable_store(struct device *dev, struct device_attribute *attr,
					       const char *buf, size_t count)
{
	bool val;
	int ret = kstrtobool(buf, &val);

	if (ret)
		return ret;
	WRITE_ONCE(cam_cpubg_pressure_enable, val);
	return count;
}
static DEVICE_ATTR_RW(cam_cpubg_pressure_enable);

static ssize_t cam_cpubg_target_load_thresh_show(struct device *dev, struct device_attribute *attr,
						 char *buf)
{
	return sysfs_emit(buf, "%d\n", READ_ONCE(cam_cpubg_target_load_thresh));
}

static ssize_t cam_cpubg_target_load_thresh_store(struct device *dev, struct device_attribute *attr,
						  const char *buf, size_t count)
{
	int val;
	int ret = kstrtoint(buf, 10, &val);

	if (ret)
		return ret;
	if (val < 0)
		return -ERANGE;
	if (val <= CAM_CPUBG_DEFAULT_TL_THRESH)
		WRITE_ONCE(cam_cpubg_target_load_thresh, val);
	return count;
}
static DEVICE_ATTR_RW(cam_cpubg_target_load_thresh);

static ssize_t cam_cpubg_max_freq_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%lu\n", READ_ONCE(cam_cpubg_max_freq));
}

static ssize_t cam_cpubg_max_freq_store(struct device *dev, struct device_attribute *attr,
					const char *buf, size_t count)
{
	unsigned long val;
	int ret = kstrtoul(buf, 10, &val);

	if (ret)
		return ret;
	if (val <= CAM_CPUBG_DEFAULT_MAX_FREQ)
		WRITE_ONCE(cam_cpubg_max_freq, val);
	return count;
}
static DEVICE_ATTR_RW(cam_cpubg_max_freq);

static struct attribute *micam_attrs[] = {
	&dev_attr_cam_cpubg_pressure_enable.attr,
	&dev_attr_cam_cpubg_target_load_thresh.attr,
	&dev_attr_cam_cpubg_max_freq.attr,
	&dev_attr_cam_memstall_max_pct.attr,
	&dev_attr_cam_memstall_mult.attr,
	NULL
};
ATTRIBUTE_GROUPS(micam);

static int micam_open(struct inode *inode, struct file *file)
{
	return READ_ONCE(micam_online) ? 0 : -ENODEV;
}

/* The camera HAL uses ioctl for control. The stock byte-stream ops return 0. */
static ssize_t micam_read(struct file *file, char __user *buf, size_t count, loff_t *pos)
{
	return 0;
}

static ssize_t micam_write(struct file *file, const char __user *buf, size_t count, loff_t *pos)
{
	return 0;
}

static long micam_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	long ret = 0;

	mutex_lock(&micam_control_lock);
	switch (cmd) {
	case MI_CAM_SCHED_ENABLE:
		/* A previous expiry must finish before a renewed enable becomes visible. */
		del_timer_sync(&micam_watchdog);
		WRITE_ONCE(micam_enabled, true);
		mod_timer(&micam_watchdog, jiffies + msecs_to_jiffies(MICAM_WATCHDOG_MS));
		break;
	case MI_CAM_SCHED_DISABLE:
		del_timer_sync(&micam_watchdog);
		WRITE_ONCE(micam_enabled, false);
		break;
	case MI_CAM_SCHED_SET_WDOG:
		del_timer_sync(&micam_watchdog);
		mod_timer(&micam_watchdog, jiffies + msecs_to_jiffies(MICAM_WATCHDOG_MS));
		break;
	case MI_CAM_SCHED_WRITE:
	case MI_CAM_SCHED_READ:
		/* OS4 accepts these encoded commands without touching their arguments. */
		break;
	default:
		ret = -EINVAL;
	}
	mutex_unlock(&micam_control_lock);
	return ret;
}

static const struct file_operations micam_fops = {
	.owner          = THIS_MODULE,
	.open           = micam_open,
	.read           = micam_read,
	.write          = micam_write,
	.unlocked_ioctl = micam_ioctl,
#ifdef CONFIG_COMPAT
	.compat_ioctl   = micam_ioctl,
#endif
};

static int __init mi_camera_init(void)
{
	struct device *device;
	int cpu, ret;

	for_each_possible_cpu(cpu) {
		per_cpu(micam_amu_data, cpu).cpu = cpu;
		raw_spin_lock_init(&per_cpu(micam_state, cpu).lock);
	}
	timer_setup(&micam_watchdog, micam_expire, 0);
	micam_major = register_chrdev(0, MI_CAM_DEV_NAME, &micam_fops);
	if (micam_major < 0)
		return micam_major;
	micam_class = class_create(MI_CAM_DEV_NAME);
	if (IS_ERR(micam_class)) {
		ret = PTR_ERR(micam_class);
		goto err_chrdev;
	}
	device = device_create_with_groups(micam_class, NULL, MKDEV(micam_major, 0),
					   NULL, micam_groups, MI_CAM_SCHED);
	if (IS_ERR(device)) {
		ret = PTR_ERR(device);
		goto err_class;
	}
	register_micam_cpu_cycles_calibration_hook(micam_calibrate_cpu_cycles);
	WRITE_ONCE(micam_online, true);
	return 0;

err_class:
	class_destroy(micam_class);
err_chrdev:
	unregister_chrdev(micam_major, MI_CAM_DEV_NAME);
	return ret;
}

static void __exit mi_cam_exit(void)
{
	WRITE_ONCE(micam_online, false);
	WRITE_ONCE(micam_enabled, false);
	unregister_micam_cpu_cycles_calibration_hook();
	timer_shutdown_sync(&micam_watchdog);
	device_destroy(micam_class, MKDEV(micam_major, 0));
	class_destroy(micam_class);
	unregister_chrdev(micam_major, MI_CAM_DEV_NAME);
}

module_init(mi_camera_init);
module_exit(mi_cam_exit);
MODULE_DESCRIPTION("mi cam sched driver");
MODULE_LICENSE("GPL v2");
