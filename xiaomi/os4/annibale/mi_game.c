// SPDX-License-Identifier: GPL-2.0-only
/* Target-rate windows for VIP tasks explicitly assigned to the game RTG. */
#include <trace/events/sched.h>
#include "os4.h"
#include "frame.h"

static unsigned int flt_target_fps;
static unsigned int frame_boost_enable;
static unsigned int game_group = 13;
static unsigned int flt_render_load;
static unsigned int target_delta;
static unsigned long windows;
static DEFINE_RAW_SPINLOCK(window_lock);
static struct os4_window window;
static unsigned long window_generation;
static bool game_active;

/* Called under window_lock. Keep the lifetime count of completed windows. */
static void reset_window(void)
{
	window = (struct os4_window){};
	WRITE_ONCE(flt_render_load, 0);
	/* Module arguments are parsed before we register the tracepoint. */
	if (game_active)
		os4_game_hint(0, 0, 0);
	/* Publish the new controls before account() can see this generation. */
	smp_store_release(&window_generation, window_generation + 1);
}

static void change_control(unsigned int *control, unsigned int value)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&window_lock, flags);
	if (*control != value) {
		WRITE_ONCE(*control, value);
		reset_window();
	}
	raw_spin_unlock_irqrestore(&window_lock, flags);
}

static int set_game_control(const char *val, const struct kernel_param *kp)
{
	unsigned int value;
	const struct kernel_param parsed = { .arg = &value };
	int ret = param_ops_uint.set(val, &parsed);

	if (ret)
		return ret;
	if ((kp->arg == &flt_target_fps && value > OS4_MAX_FPS) ||
	    (kp->arg == &frame_boost_enable && value > 1) ||
	    (kp->arg == &game_group && !os4_valid(GROUP, value)))
		return -ERANGE;
	change_control(kp->arg, value);
	return 0;
}

static int get_game_control(char *buf, const struct kernel_param *kp)
{
	return param_ops_uint.get(buf, kp);
}

static const struct kernel_param_ops game_control_ops = {
	.set = set_game_control,
	.get = get_game_control,
};
module_param_cb(flt_target_fps, &game_control_ops, &flt_target_fps, 0644);
__MODULE_PARM_TYPE(flt_target_fps, "uint");
module_param_cb(frame_boost_enable, &game_control_ops, &frame_boost_enable, 0644);
__MODULE_PARM_TYPE(frame_boost_enable, "uint");
module_param_cb(game_group, &game_control_ops, &game_group, 0600);
__MODULE_PARM_TYPE(game_group, "uint");
module_param(flt_render_load, uint, 0444);
module_param(windows, ulong, 0444);
MODULE_PARM_DESC(flt_target_fps, "VIP CPU-time sampling rate (1-240), disabled at zero");
MODULE_PARM_DESC(frame_boost_enable, "Request a one-window schedutil hint at high load (1)");
MODULE_PARM_DESC(game_group, "VIP game RTG (1-19), disabled at zero");

void mi_set_flt_target_delta(int delta)
{
	if (delta >= 0 && delta <= 10000)
		change_control(&target_delta, delta);
}
EXPORT_SYMBOL_GPL(mi_set_flt_target_delta);

static void account(void *unused, struct task_struct *p, u64 runtime, u64 vruntime)
{
	/* Pair with reset_window() before filtering tasks outside the lock. */
	unsigned long generation = smp_load_acquire(&window_generation);
	unsigned int group;
	unsigned long flags;
	u64 now;

	if (!READ_ONCE(flt_target_fps) || !runtime)
		return;
	group = READ_ONCE(game_group);
	if (!group || group != plat_sched_get_group_id(p) || !is_vip_task(p))
		return;
	raw_spin_lock_irqsave(&window_lock, flags);
	/* Discard a sample that raced a change, even a rapid disable/re-enable. */
	if (!game_active || generation != window_generation)
		goto out;
	now = ktime_get_ns();
	if (os4_sample(&window, now, runtime, flt_target_fps, target_delta, group) > 0) {
		WRITE_ONCE(flt_render_load, window.load);
		WRITE_ONCE(windows, windows + 1);
		if (frame_boost_enable && window.load >= 640)
			os4_game_hint(group, window.load, now + window.period);
		else
			os4_game_hint(0, 0, 0);
	}
out:
	raw_spin_unlock_irqrestore(&window_lock, flags);
}

static int __init game_start(void)
{
	unsigned long flags;
	int ret = register_trace_sched_stat_runtime(account, NULL);

	if (ret)
		return ret;
	raw_spin_lock_irqsave(&window_lock, flags);
	game_active = true;
	raw_spin_unlock_irqrestore(&window_lock, flags);
	return 0;
}

static void __exit game_stop(void)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&window_lock, flags);
	reset_window();
	game_active = false;
	raw_spin_unlock_irqrestore(&window_lock, flags);
	unregister_trace_sched_stat_runtime(account, NULL);
	tracepoint_synchronize_unregister();
}
module_init(game_start);
module_exit(game_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale game VIP runtime windows and expiring RTG load hints");
