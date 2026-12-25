/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_SCENE_POLICY_H
#define ANNIBALE_SCENE_POLICY_H

/* The knob is a count of 10 MiB units. Readback is in 4 KiB pages. */
#define SCENE_THRESHOLD_UNIT 2560U
#define SCENE_FILE_LIMIT 51200UL
#define SCENE_MAX 200

static inline int scene_value(long available, unsigned int threshold,
			      bool kswapd, int background, int direct,
			      bool prefer_file, unsigned long inactive)
{
	if (available < (long)threshold)
		return 0;
	if (kswapd)
		return background;
	if (prefer_file && inactive > SCENE_FILE_LIMIT)
		return 0;
	return direct;
}

static inline bool scene_prefer_file(bool enabled, const char *thread,
				     const char *leader, int oom_adj)
{
	return enabled && strcmp(thread, "swapon01") &&
	       (!oom_adj || !strcmp(leader, "com.miui.home"));
}

#endif
