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
module_param(flt_target_fps, uint, 0644);
module_param(frame_boost_enable, uint, 0644);
module_param(game_group, uint, 0600);
module_param(flt_render_load, uint, 0444);
module_param(windows, ulong, 0444);
MODULE_PARM_DESC(flt_target_fps, "VIP CPU-time sampling rate (1-240), disabled at zero");
MODULE_PARM_DESC(frame_boost_enable, "Request a one-window schedutil hint at high load (1)");

static DEFINE_RAW_SPINLOCK(window_lock);
static struct os4_window window;

void mi_set_flt_target_delta(int delta)
{
	if (delta >= 0 && delta <= 10000)
		WRITE_ONCE(target_delta, delta);
}
EXPORT_SYMBOL_GPL(mi_set_flt_target_delta);

static void account(void *unused, struct task_struct *p, u64 runtime, u64 vruntime)
{
	unsigned int fps = READ_ONCE(flt_target_fps);
	unsigned int group;
	unsigned long flags;
	u64 now;

	if (!fps || fps > OS4_MAX_FPS || !runtime)
		return;
	group = READ_ONCE(game_group);
	if (!group || group != plat_sched_get_group_id(p) || !is_vip_task(p))
		return;
	raw_spin_lock_irqsave(&window_lock, flags);
	now = ktime_get_ns();
	if (os4_sample(&window, now, runtime, fps, READ_ONCE(target_delta), group) > 0) {
		WRITE_ONCE(flt_render_load, window.load);
		WRITE_ONCE(windows, windows + 1);
		if (READ_ONCE(frame_boost_enable) == 1 && window.load >= 640)
			os4_game_hint(group, window.load, now + window.period);
		else
			os4_game_hint(0, 0, 0);
	}
	raw_spin_unlock_irqrestore(&window_lock, flags);
}

static int __init game_start(void)
{
	return register_trace_sched_stat_runtime(account, NULL);
}

static void __exit game_stop(void)
{
	unregister_trace_sched_stat_runtime(account, NULL);
	tracepoint_synchronize_unregister();
	os4_game_hint(0, 0, 0);
}
module_init(game_start);
module_exit(game_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale game VIP runtime windows and expiring RTG load hints");
