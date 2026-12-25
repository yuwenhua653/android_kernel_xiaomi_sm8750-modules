/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_MIST_MATH_H
#define ANNIBALE_MIST_MATH_H

/* No cross-slot deltas if a frequency appears, disappears or resets. */
static inline u32 residency_mhz(const struct ddr_freq_residency *old,
				const struct ddr_freq_residency *now, int count)
{
	u64 weighted = 0, ticks = 0;
	int i;

	for (i = 0; i < count; i++) {
		u64 delta, product;

		if (!now[i].freq || now[i].freq != old[i].freq ||
		    old[i].residency > now[i].residency)
			return 0;
		delta = now[i].residency - old[i].residency;
		if (__builtin_mul_overflow(delta, now[i].freq, &product) ||
		    __builtin_add_overflow(weighted, product, &weighted) ||
		    __builtin_add_overflow(ticks, delta, &ticks))
			return 0;
	}
	return ticks ? weighted / ticks : 0;
}

struct gflt_load_info {
	u64 total_time;
	u64 busy_time;
	u64 ram_time;
	u64 ram_wait;
};

static inline u64 calibrated(struct gflt_load_info v, u32 threshold)
{
	if (!v.total_time || !v.ram_time || v.ram_wait > v.ram_time ||
	    v.busy_time > v.total_time || v.busy_time <= v.ram_wait || threshold >= 100)
		return 0;
	/* Preserve floor(wait * 100 / time) > threshold without overflow. */
	threshold++;
	if (v.ram_wait < v.ram_time / 100 * threshold +
	    ((v.ram_time % 100) * threshold + 99) / 100)
		return 0;
	return v.busy_time - v.ram_wait;
}
#endif
