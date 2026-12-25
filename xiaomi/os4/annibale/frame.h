/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_FRAME_H
#define ANNIBALE_FRAME_H
#include "policy.h"

struct os4_window {
	unsigned long long start;
	unsigned long period;
	unsigned long long runtime;
	unsigned int group;
	unsigned int load;
};

/* This is a CPU-time window, not a hardware presentation timestamp. */
static inline int os4_sample(struct os4_window *window, unsigned long long now,
			     unsigned long long runtime, unsigned int fps,
			     unsigned int delta, unsigned int group)
{
	unsigned long period;
	unsigned long long elapsed;

	if (!group || group >= OS4_NR_GROUPS || !fps || fps > OS4_MAX_FPS ||
	    delta > 10000)
		return -1;
	period = os4_max(1000000000U / fps, delta * 10000U);
	elapsed = now - window->start;
	if (group != window->group || period != window->period || now < window->start ||
	    elapsed >= 2 * period) {
		*window = (struct os4_window){ .start = now, .period = period, .group = group };
		elapsed = 0;
	}
	if (runtime >= period - window->runtime)
		window->runtime = period;
	else
		window->runtime += runtime;
	if (elapsed < period)
		return 0;
	window->load = window->runtime * OS4_UTIL_SCALE / period;
	window->start = now;
	window->runtime = 0;
	return 1;
}
#endif
