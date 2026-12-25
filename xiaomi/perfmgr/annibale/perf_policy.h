/* SPDX-License-Identifier: GPL-2.0-only */
/* Copyright (C) 2021 Xiaomi Inc. */
#ifndef ANNIBALE_PERF_POLICY_H
#define ANNIBALE_PERF_POLICY_H

/* CPU thresholds are policy inputs, never hardware table writes. */
struct perf_remap {
	unsigned int cpu;
	unsigned int memory;
};

static const struct perf_remap ddr_map[] = {
	{ 1500000, 3187000 }, { 1400000, 2736000 },
	{ 1300000, 2092000 }, { 1200000, 1708000 },
};

static const struct perf_remap l3_map[] = {
	{ 1700000, 1689600 }, { 1500000, 1478400 },
	{ 1300000, 1267200 }, { 1200000, 1056000 },
};

static inline unsigned int perf_target(unsigned int cpu, const struct perf_remap *map,
				       unsigned int size, unsigned int max_khz)
{
	unsigned int i;

	for (i = 0; i < size; i++)
		if (cpu > map[i].cpu)
			return map[i].memory <= max_khz ? map[i].memory : 0;
	return 0;
}

static inline int perf_level(int previous, int delta, int min_level, int max_level)
{
	int next = previous - delta;

	if (next < min_level)
		next = min_level;
	if (next > max_level)
		next = max_level;
	return next < 0 ? 0 : (next > 27 ? 27 : next);
}
#endif
