// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (C) 2021 Xiaomi Inc.
 * Derived from the MiCode warsaw-w-oss frame policy and ioctl interface.
 * Per-policy requests are owned and withdrawn exclusively by this module.
 */
#include <linux/compat.h>
#include <linux/cpu.h>
#include <linux/threads.h>
#include <linux/cpufreq.h>
#include <linux/pid.h>
#include <linux/sched/signal.h>
#include <linux/uaccess.h>
#include "perfmgr.h"
#include "perf_policy.h"

#define MAX_BUFFERS 8
#define FRAME_UNIT 5
#define MAX_CPU_ID 7
#define LEVEL_COUNT 28

DEFINE_MUTEX(perf_lock);
bool perf_online;
static struct proc_dir_entry *root;
static struct kobject *policy_kobj;

static int set_setting(const char *buf, const struct kernel_param *kp)
{
	struct perf_setting *s = kp->arg;
	int val, err = kstrtoint(buf, 0, &val);

	if (err)
		return err;
	mutex_lock(&perf_lock);
	if (val < s->lower || val > s->upper) {
		err = -ERANGE;
	} else {
		WRITE_ONCE(*s->value, val);
		if (s->changed && perf_online)
			s->changed(val);
	}
	mutex_unlock(&perf_lock);
	return err;
}

static int get_setting(char *buf, const struct kernel_param *kp)
{
	struct perf_setting *s = kp->arg;

	return scnprintf(buf, PAGE_SIZE, "%d\n", READ_ONCE(*s->value));
}

const struct kernel_param_ops perf_param_ops = {
	.set = set_setting,
	.get = get_setting,
};

static void toggle(int on);
PERF_BOOL(buffer_bypass, 1);
PERF_BOOL(buffer_stop, 0);
PERF_BOOL(single_layer, 0);
PERF_INT(buffer_timeout_us, 80000, 1000, 1000000);
PERF_INT(debug_mask_perfmgr, 0, 0, 63);
PERF_CONTROL(perfmgr_enable, 0, 0, 1, toggle);
PERF_INT(r_freq_level, 0, 0, 27);
PERF_INT(timeout_r_freq_level, 2, 0, 27);
PERF_BOOL(r_perf, 1);
PERF_INT(r_step, 750, 1, 30000);
PERF_INT(p_freq_level, 1, 0, 27);
PERF_BOOL(p_perf, 0);
PERF_INT(p_step, 750, 1, 30000);
PERF_INT(nor_f_keep, 12, 0, 10000);
PERF_INT(cons_no_j_cnt, 10, 0, 10000);
PERF_INT(j_f_k_count, 25, 0, 10000);
PERF_INT(max_freq_limit_level, 27, 0, 27);
PERF_INT(fast_down_level_thres, 50, 0, 100);
PERF_INT(fast_down_circle_base, 5, 1, 1000);
PERF_INT(fast_down_freq_level, -2, -27, -1);
PERF_INT(f_t_fps, -1, -1, 240);
PERF_INT(cpu5_offset, 0, -500000, 500000);
PERF_INT(cpu7_offset, 0, -500000, 500000);
PERF_BOOL(b_minfreq, 0);
PERF_INT(scaling_a, 380, 0, 50000);
PERF_INT(scaling_a_thres, 550, 0, 50000);
PERF_INT(scaling_r_thres, 700, 0, 50000);
PERF_INT(scaling_b, -50, -50000, 5000);
PERF_INT(scaling_c, 3, 0, 10000);
PERF_BOOL(load_reset, 1);
PERF_INT(load_scaling_x, 10, 0, 30);
PERF_INT(load_scaling_y, -1, -1000, 1000);
PERF_BOOL(t_fps_49, 0);
PERF_BOOL(t_fps_61, 0);
PERF_BOOL(t_fps_91, 0);
PERF_BOOL(t_fps_121, 0);
PERF_INT(l_cpu_start, 0, 0, 7);
PERF_INT(min_freq_limit_level_limit, 0, 0, 27);
PERF_INT(f_minfreq, 384000, 0, 5000000);
PERF_INT(f_left_minfreq, 384000, 0, 5000000);
PERF_INT(f_rescue_minfreq, 1800000, 0, 5000000);
PERF_BOOL(better_perf, 1);
PERF_INT(perf_count, 1, 0, 10000);
PERF_INT(timeout, 6000, 100, 50000);
PERF_INT(timeout_144, 9100, 100, 50000);
PERF_INT(timeout_120, 13000, 100, 50000);
PERF_INT(timeout_90, 16600, 100, 50000);
PERF_INT(timeout_60, 25000, 100, 50000);
PERF_INT(timeout_49, 27000, 100, 50000);
PERF_INT(timeout_30, 44000, 100, 50000);
PERF_INT(timeout_left, 2333, 100, 50000);
PERF_BOOL(sf_comp_hint_enable, 0);

static const int cpufreq_table5[LEVEL_COUNT] = {
	2784000, 2784000, 2784000, 2400000, 2400000, 2400000, 2227200,
	2227200, 2227200, 1996800, 1996800, 1996800, 1785600, 1785600,
	1555200, 1555200, 1363200, 1363200, 1152000, 1152000, 960000,
	960000, 748800, 748800, 556800, 556800, 384000, 384000,
};

static const int cpufreq_table7[LEVEL_COUNT] = {
	4089600, 4089600, 3801600, 3801600, 3513600, 3513600, 3283200,
	3283200, 3072000, 3072000, 2841600, 2841600, 2649600, 2649600,
	2438400, 2438400, 2246400, 2246400, 1958400, 1958400, 1689600,
	1689600, 1401600, 1401600, 1017600, 1017600, 614400, 614400,
};

struct cpu_limits {
	struct cpufreq_policy *policy;
	struct freq_qos_request high, low;
};

struct frame_stream {
	struct pid *task;
	u64 id;
	u64 last_ns;
	u64 last_down_ns;
	u32 frames[FRAME_UNIT];
	unsigned int samples;
	unsigned int smooth;
	unsigned int down_count;
	unsigned int fps;
	bool rescued;
};

static struct cpu_limits limits[MAX_CPU_ID + 1];
static struct frame_stream streams[MAX_BUFFERS];
static int current_level, latest_fps = 60;
static bool relaxing, limits_active;
static unsigned long expires;
static void expire_cpu(struct work_struct *work);
static DECLARE_DELAYED_WORK(cpu_timer, expire_cpu);

static void release_cpu(void)
{
	int i;

	limits_active = false;

	for (i = 0; i < ARRAY_SIZE(limits); i++) {
		struct cpu_limits *l = &limits[i];

		if (!l->policy)
			continue;
		freq_qos_update_request(&l->low, FREQ_QOS_MIN_DEFAULT_VALUE);
		freq_qos_update_request(&l->high, FREQ_QOS_MAX_DEFAULT_VALUE);
	}
}

static void drop_cpu(void)
{
	int i;

	for (i = ARRAY_SIZE(limits) - 1; i >= 0; i--) {
		struct cpu_limits *l = &limits[i];

		if (!l->policy)
			continue;
		if (freq_qos_request_active(&l->low))
			freq_qos_remove_request(&l->low);
		if (freq_qos_request_active(&l->high))
			freq_qos_remove_request(&l->high);
		cpufreq_cpu_put(l->policy);
		l->policy = NULL;
	}
}

static int setup_cpu(void)
{
	unsigned int cpu;
	int err;

	cpus_read_lock();
	for_each_online_cpu(cpu) {
		struct cpufreq_policy *p;
		struct cpu_limits *l;
		unsigned int first;

		if (cpu > MAX_CPU_ID)
			continue;
		p = cpufreq_cpu_get(cpu);
		if (!p) {
			err = -EPROBE_DEFER;
			goto fail;
		}
		first = cpumask_first(p->related_cpus);
		if (first >= ARRAY_SIZE(limits) || limits[first].policy) {
			cpufreq_cpu_put(p);
			continue;
		}
		l = &limits[first];
		l->policy = p;
		err = freq_qos_add_request(&p->constraints, &l->high, FREQ_QOS_MAX,
					   FREQ_QOS_MAX_DEFAULT_VALUE);
		if (err < 0)
			goto fail;
		err = freq_qos_add_request(&p->constraints, &l->low, FREQ_QOS_MIN,
					   FREQ_QOS_MIN_DEFAULT_VALUE);
		if (err < 0)
			goto fail;
	}
	cpus_read_unlock();
	return 0;
fail:
	cpus_read_unlock();
	drop_cpu();
	return err;
}

static int apply_cpu(int level, int floor_khz)
{
	int i, ret;
	unsigned int fastest = 0;

	for (i = 0; i < ARRAY_SIZE(limits); i++) {
		struct cpu_limits *l = &limits[i];
		struct cpufreq_policy *p = l->policy;
		int high, low;

		if (!p)
			continue;
		if (cpumask_last(p->related_cpus) < l_cpu_start) {
			high = FREQ_QOS_MAX_DEFAULT_VALUE;
			low = FREQ_QOS_MIN_DEFAULT_VALUE;
		} else {
			high = i < 6 ? cpufreq_table5[level] + cpu5_offset :
				       cpufreq_table7[level] + cpu7_offset;
			high = clamp_t(int, high, p->cpuinfo.min_freq, p->cpuinfo.max_freq);
			low = min_t(int, floor_khz, min_t(int, high, READ_ONCE(p->max)));
			fastest = max_t(unsigned int, high, fastest);
		}
		/* Drop our previous floor before a potentially lower ceiling. */
		ret = freq_qos_update_request(&l->low, FREQ_QOS_MIN_DEFAULT_VALUE);
		if (ret < 0)
			goto fail;
		ret = freq_qos_update_request(&l->high, high);
		if (ret < 0)
			goto fail;
		ret = freq_qos_update_request(&l->low, low);
		if (ret < 0)
			goto fail;
	}
	limits_active = true;
	if (!relaxing)
		perf_ddr_vote(fastest);
	return 0;
fail:
	release_cpu();
	perf_ddr_release();
	return ret;
}

static void arm_timeout(unsigned int us)
{
	unsigned long delay = max_t(unsigned long, 1, usecs_to_jiffies(us));

	expires = jiffies + delay;
	mod_delayed_work(system_wq, &cpu_timer, delay);
}

static void expire_cpu(struct work_struct *work)
{
	unsigned long now;

	mutex_lock(&perf_lock);
	now = jiffies;
	if (!perf_online || !perfmgr_enable || !limits_active)
		goto out;
	if (time_before(now, expires)) {
		mod_delayed_work(system_wq, &cpu_timer, expires - now);
		goto out;
	}
	if (better_perf && !relaxing) {
		relaxing = true;
		current_level = perf_level(current_level, timeout_r_freq_level,
					   min_freq_limit_level_limit, max_freq_limit_level);
		if (!apply_cpu(0, f_left_minfreq))
			arm_timeout(timeout_left);
	} else {
		release_cpu();
	}
out:
	mutex_unlock(&perf_lock);
}

static void disconnect(struct frame_stream *s)
{
	put_pid(s->task);
	memset(s, 0, sizeof(*s));
}

static void toggle(int on)
{
	int i;

	if (on)
		return;
	cancel_delayed_work(&cpu_timer);
	release_cpu();
	perf_ddr_release();
	perf_gpu_reset();
	for (i = 0; i < ARRAY_SIZE(streams); i++)
		disconnect(&streams[i]);
	current_level = 0;
	latest_fps = 60;
}

static unsigned int estimate_fps(u64 avg)
{
	if (f_t_fps > 0)
		return f_t_fps;
	if (avg < 8130)
		return 144;
	if (avg < 10753)
		return t_fps_121 ? 121 : 120;
	if (avg < 16129)
		return t_fps_91 ? 91 : 90;
	if (avg < (t_fps_49 ? 20000 : 21277))
		return t_fps_61 ? 61 : 60;
	if (avg < 31250)
		return t_fps_49 ? 49 : 45;
	return 30;
}

static int timeout_for(unsigned int fps)
{
	if (!better_perf)
		return timeout;
	if (fps >= 144)
		return timeout_144;
	if (fps >= 120)
		return timeout_120;
	if (fps >= 90)
		return timeout_90;
	if (fps >= 60)
		return timeout_60;
	return fps >= 45 ? timeout_49 : timeout_30;
}

static int frame_event(struct frame_stream *s, u64 now)
{
	u64 elapsed = now - s->last_ns, sum = 0, single, window;
	int delta = 0, floor = f_minfreq;
	unsigned int i, keep, circle;

	s->last_ns = now;
	if (!elapsed || elapsed > (u64)buffer_timeout_us * NSEC_PER_USEC) {
		s->samples = 0;
		s->smooth = 0;
		return 0;
	}
	memmove(s->frames, s->frames + 1, (FRAME_UNIT - 1) * sizeof(u32));
	s->frames[FRAME_UNIT - 1] = elapsed / NSEC_PER_USEC;
	if (s->samples < FRAME_UNIT)
		s->samples++;
	if (s->samples < FRAME_UNIT)
		return 0;
	for (i = 0; i < FRAME_UNIT; i++)
		sum += s->frames[i];
	s->fps = estimate_fps(sum / FRAME_UNIT);
	latest_fps = s->fps;
	single = (u64)s->frames[FRAME_UNIT - 1] * s->fps;
	window = sum * s->fps;

	/* Predict from the five-frame total and rescue isolated slow frames. */
	if (single > 1000000 + 1000 * scaling_r_thres) {
		s->rescued = true;
		s->smooth = 0;
		delta = r_freq_level + 1;
		if (r_perf)
			delta += min_t(u64, 4, (single - 1000000) / (r_step * 1000));
		else if (r_step > 300 && single > 1000000 + 1000 * (r_step + scaling_r_thres))
			delta++;
		floor = f_rescue_minfreq;
	} else if (window > 5000000 + 1000 * scaling_a) {
		delta = 1;
		if (p_perf || window > 5000000 + 1000 * scaling_a_thres)
			delta += p_freq_level;
		if (window > 5000000 + 1000 * (scaling_a_thres + p_step))
			delta++;
		if (p_perf && window > 5000000 + 1000 * (scaling_a_thres + 2 * p_step))
			delta++;
	} else if (window < 5000000 - scaling_b * 1000) {
		s->smooth++;
		keep = nor_f_keep + (s->rescued ? j_f_k_count : 0);
		if ((s->smooth >= keep || (cons_no_j_cnt && s->smooth > cons_no_j_cnt)) &&
		    now - s->last_down_ns > (u64)scaling_c * NSEC_PER_MSEC / s->fps) {
			circle = max(3, fast_down_circle_base);
			delta = current_level < fast_down_level_thres && !(s->down_count++ % circle)
				? fast_down_freq_level : -1;
			s->last_down_ns = now;
			s->smooth = 0;
			s->rescued = false;
		} else if (!better_perf || s->smooth <= perf_count) {
			return 0;
		}
	}
	if (load_reset && delta >= 0) {
		s64 target = USEC_PER_SEC / s->fps;

		target += (target * load_scaling_y) >> load_scaling_x;
		s->frames[FRAME_UNIT - 1] = clamp_t(s64, target, 1, buffer_timeout_us);
	}
	if (b_minfreq && !s->rescued)
		floor = FREQ_QOS_MIN_DEFAULT_VALUE;
	current_level = perf_level(current_level, delta, min_freq_limit_level_limit,
				   max_freq_limit_level);
	if (debug_mask_perfmgr)
		pr_debug("perfmgr: fps=%u level=%d\n", s->fps, current_level);
	relaxing = false;
	arm_timeout(timeout_for(s->fps));
	return apply_cpu(current_level, floor);
}

static int dispatch(const struct _BUFFER_PACKAGE *msg, unsigned int cmd)
{
	struct frame_stream *stream = NULL, *empty = NULL;
	char comm[TASK_COMM_LEN];
	struct task_struct *task;
	struct pid *pid;
	int ret = 0, i;
	u64 now;

	if (!perf_online || !perfmgr_enable)
		return -EAGAIN;
	if (!msg->pid || msg->pid > PID_MAX_LIMIT)
		return -EINVAL;
	if (cmd == BUFFER_GPU_HINT)
		return msg->start <= 1 ? perf_gpu_event(msg, latest_fps) : -EINVAL;
	if (cmd == BUFFER_QUEUE && msg->start > 2)
		return -EINVAL;
	if (cmd == BUFFER_QUEUE && !msg->start)
		return 0;
	pid = find_get_pid(msg->pid);
	if (!pid)
		return -ESRCH;
	task = get_pid_task(pid, PIDTYPE_PID);
	if (!task) {
		ret = -ESRCH;
		goto out;
	}
	get_task_comm(comm, task);
	put_task_struct(task);
	if ((!strcmp(comm, "surfaceflinger") && buffer_stop) ||
	    (buffer_bypass && msg->start != 2 &&
	     (!strcmp(comm, "surfaceflinger") || !strcmp(comm, "curitycenter:ui"))))
		goto out;

	now = ktime_get_ns();
	for (i = 0; i < ARRAY_SIZE(streams); i++) {
		struct frame_stream *s = &streams[i];

		if (s->task && now - s->last_ns > (u64)buffer_timeout_us * NSEC_PER_USEC)
			disconnect(s);
		if (!s->task) {
			if (!empty)
				empty = s;
		} else if (s->task == pid && s->id == msg->identifier) {
			stream = s;
		} else if (single_layer && cmd == BUFFER_QUEUE) {
			goto out;
		}
	}
	if (cmd == BUFFER_QUEUE_CONNECT && !msg->connectedAPI) {
		if (stream)
			disconnect(stream);
		goto out;
	}
	if (!stream) {
		if (!empty) {
			ret = -ENOSPC;
			goto out;
		}
		stream = empty;
		stream->id = msg->identifier;
		stream->task = get_pid(pid);
		stream->last_ns = now;
		goto out;
	}
	if (cmd == BUFFER_QUEUE) {
		if (msg->start == 1)
			ret = frame_event(stream, now);
		else if (sf_comp_hint_enable)
			pr_debug("perfmgr: queue to SF %llu us\n",
				 (now - stream->last_ns) / NSEC_PER_USEC);
	}
out:
	put_pid(pid);
	return ret;
}

static long perf_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct _BUFFER_PACKAGE msg;
	int ret;

	if (cmd != BUFFER_QUEUE && cmd != BUFFER_QUEUE_CONNECT && cmd != BUFFER_GPU_HINT)
		return -ENOTTY;
	if (!(file->f_mode & FMODE_WRITE) && !capable(CAP_SYS_NICE))
		return -EPERM;
	if (copy_from_user(&msg, (void __user *)arg, sizeof(msg)))
		return -EFAULT;
	mutex_lock(&perf_lock);
	ret = dispatch(&msg, cmd);
	mutex_unlock(&perf_lock);
	return ret;
}

#ifdef CONFIG_COMPAT
static long perf_compat_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	return perf_ioctl(file, cmd, (unsigned long)compat_ptr(arg));
}
#endif

static const struct proc_ops ioctl_ops = {
	.proc_ioctl = perf_ioctl,
#ifdef CONFIG_COMPAT
	.proc_compat_ioctl = perf_compat_ioctl,
#endif
};

static int gpu_open(struct inode *inode, struct file *file)
{
	return single_open(file, perf_gpu_show, NULL);
}

static const struct proc_ops gpu_ops = {
	.proc_open = gpu_open,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static ssize_t state_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	ssize_t n;

	mutex_lock(&perf_lock);
	n = sysfs_emit(buf, "enabled=%d active=%d level=%d fps=%d\n", perfmgr_enable,
		       limits_active, current_level, latest_fps);
	mutex_unlock(&perf_lock);
	return n;
}

static struct kobj_attribute state_attr = __ATTR_RO(state);

static int __init perfmgr_init(void)
{
	struct device *dev;
	int err;

	BUILD_BUG_ON(sizeof(struct _BUFFER_PACKAGE) != 40);
	err = perf_votes_start();
	if (err)
		return err;
	err = setup_cpu();
	if (err)
		goto votes;
	err = -ENODEV;
	dev = bus_get_dev_root(&cpu_subsys);
	if (!dev)
		goto cpu;
	policy_kobj = kobject_create_and_add("perfmgr_policy", &dev->kobj);
	put_device(dev);
	err = -ENOMEM;
	if (!policy_kobj)
		goto cpu;
	err = sysfs_create_file(policy_kobj, &state_attr.attr);
	if (err)
		goto kobj;
	err = -ENOMEM;
	root = proc_mkdir("perfmgr", NULL);
	if (!root)
		goto state;
	if (!proc_create("perf_ioctl", 0660, root, &ioctl_ops) ||
	    !proc_create("perfmgr_gpu", 0440, root, &gpu_ops))
		goto proc;
	mutex_lock(&perf_lock);
	WRITE_ONCE(perf_online, true);
	mutex_unlock(&perf_lock);
	return 0;
proc:
	proc_remove(root);
state:
	sysfs_remove_file(policy_kobj, &state_attr.attr);
kobj:
	kobject_put(policy_kobj);
cpu:
	drop_cpu();
votes:
	perf_votes_stop();
	return err;
}

static void __exit perfmgr_exit(void)
{
	mutex_lock(&perf_lock);
	WRITE_ONCE(perf_online, false);
	mutex_unlock(&perf_lock);
	proc_remove(root);
	sysfs_remove_file(policy_kobj, &state_attr.attr);
	cancel_delayed_work_sync(&cpu_timer);
	mutex_lock(&perf_lock);
	toggle(0);
	perf_gpu_stop();
	mutex_unlock(&perf_lock);
	drop_cpu();
	perf_votes_stop();
	kobject_put(policy_kobj);
}

module_init(perfmgr_init);
module_exit(perfmgr_exit);
MODULE_DESCRIPTION("Xiaomi frame performance management for annibale");
MODULE_LICENSE("GPL v2");
