// SPDX-License-Identifier: GPL-2.0-only
/* Explicit user-space frame boundaries and measured load, no task pinning. */
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/time64.h>

#include "annibale_sched.h"

#define FRAME_HISTORY	16

struct frame_record {
	struct annibale_frame sample;
	bool late;
	bool requested;
	int result;
};

/* Accessed only through this module's serialized parameter callbacks. */
static struct annibale_runtime last_boundary;
static struct frame_record history[FRAME_HISTORY];
static unsigned int frame_count;
static unsigned int frame_head;
static unsigned int flt_target_fps = 60;
static unsigned int migt_thresh = 850;
static unsigned int frame_boost_enable;
static bool frames_ready;

static int set_frame_control(const char *val, const struct kernel_param *kp)
{
	unsigned int value;
	int ret = kstrtouint(val, 10, &value);

	if (ret)
		return ret;
	if ((kp->arg == &flt_target_fps && (value < 15 || value > 240)) ||
	    (kp->arg == &migt_thresh && (!value || value > 1000)) ||
	    (kp->arg == &frame_boost_enable && value > 1))
		return -ERANGE;
	*(unsigned int *)kp->arg = value;
	/* Never make a decision across a parameter change. */
	memset(&last_boundary, 0, sizeof(last_boundary));
	frame_count = 0;
	frame_head = 0;
	return 0;
}

static const struct kernel_param_ops frame_control_ops = {
	.set = set_frame_control,
	.get = param_get_uint,
};
module_param_cb(flt_target_fps, &frame_control_ops, &flt_target_fps, 0600);
__MODULE_PARM_TYPE(flt_target_fps, "uint");
module_param_cb(migt_thresh, &frame_control_ops, &migt_thresh, 0600);
__MODULE_PARM_TYPE(migt_thresh, "uint");
module_param_cb(frame_boost_enable, &frame_control_ops, &frame_boost_enable, 0600);
__MODULE_PARM_TYPE(frame_boost_enable, "uint");
MODULE_PARM_DESC(flt_target_fps, "Frame deadline in frames per second, 15..240");
MODULE_PARM_DESC(migt_thresh, "Minimum busy CPU load in permille, 1..1000");
MODULE_PARM_DESC(frame_boost_enable, "Request a floor on a busy late frame, 0 or 1");

static int frame_end(const char *val, const struct kernel_param *kp)
{
	struct frame_record record = {};
	struct annibale_frame *sample = &record.sample;
	u64 deadline;
	int ret;

	/* A load-time argument must never submit a request. */
	if (!frames_ready || !sysfs_streq(val, "1"))
		return -EINVAL;
	ret = annibale_sample_frame(&last_boundary, sample);
	if (ret) {
		frame_count = 0;
		frame_head = 0;
		/* A new baseline needs a second boundary before a frame exists. */
		return ret == -EAGAIN ? 0 : ret;
	}
	deadline = div_u64(NSEC_PER_SEC, flt_target_fps);
	record.late = sample->elapsed_ns > deadline;
	if (frame_boost_enable && record.late && sample->elapsed_ns <= 3 * deadline &&
	    sample->peak_permille >= migt_thresh) {
		record.requested = true;
		record.result = annibale_request_boost(sample->generation, sample->cpu);
	}
	history[frame_head] = record;
	frame_head = (frame_head + 1) % FRAME_HISTORY;
	if (frame_count < FRAME_HISTORY)
		frame_count++;
	return 0;
}

static const struct kernel_param_ops boundary_ops = { .set = frame_end };
module_param_cb(frame_end, &boundary_ops, NULL, 0200);
MODULE_PARM_DESC(frame_end, "Write 1 at each frame boundary");

static int read_frames(char *buf, const struct kernel_param *kp)
{
	struct annibale_runtime now;
	unsigned int i, index;
	int len;

	if (annibale_pkg_snapshot(&now) || now.generation != last_boundary.generation)
		return sysfs_emit(buf, "inactive\n");
	len = sysfs_emit(buf, "ns runtime_ns cpu peak_permille total_permille late requested result\n");
	for (i = 0; i < frame_count; i++) {
		const struct frame_record *r;

		index = (frame_head + FRAME_HISTORY - frame_count + i) % FRAME_HISTORY;
		r = &history[index];
		len += sysfs_emit_at(buf, len, "%llu %llu %u %u %u %d %d %d\n",
				     r->sample.elapsed_ns, r->sample.runtime_ns, r->sample.cpu,
				     r->sample.peak_permille, r->sample.total_permille,
				     r->late, r->requested, r->result);
	}
	return len;
}

static const struct kernel_param_ops history_ops = { .get = read_frames };
module_param_cb(history_load, &history_ops, NULL, 0400);

static int __init frames_init(void)
{
	kernel_param_lock(THIS_MODULE);
	frames_ready = true;
	kernel_param_unlock(THIS_MODULE);
	return 0;
}

static void __exit frames_exit(void)
{
	kernel_param_lock(THIS_MODULE);
	frames_ready = false;
	kernel_param_unlock(THIS_MODULE);
}

module_init(frames_init);
module_exit(frames_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale frame deadline and CPU load monitor");
