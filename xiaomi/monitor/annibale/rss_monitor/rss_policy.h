/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_RSS_POLICY_H
#define ANNIBALE_RSS_POLICY_H

enum rss_key { ENABLE, RSS_KB, TIME_MS, DEBUG_STATS, RATE, PENDING, STATS };

static inline bool valid_setting(enum rss_key key, unsigned long value)
{
	switch (key) {
	case ENABLE:
	case DEBUG_STATS:
		return value <= 1;
	case STATS:
		return value == 1;
	case RSS_KB:
		return value && value <= (1UL << 26);
	case TIME_MS:
		return value && value <= 3600000;
	case RATE:
		return value && value <= 256;
	case PENDING:
		return value && value <= 512;
	}
	return false;
}

static inline bool rss_due(u64 previous, u64 sample, u64 threshold,
			   unsigned long now, unsigned long last,
			   unsigned long interval, bool reported)
{
	u64 change = sample > previous ? sample - previous : previous - sample;

	return change >= threshold && (!reported || now - last >= interval);
}

static inline bool rss_admit(unsigned long now, unsigned long *window,
			     unsigned int *used, unsigned int rate,
			     unsigned int pending, unsigned int limit)
{
	if (now - *window >= HZ) {
		*window = now;
		*used = 0;
	}
	if (*used >= rate || pending >= limit)
		return false;
	(*used)++;
	return true;
}
#endif
