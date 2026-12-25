// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint16_t u16;
typedef int32_t s32;
typedef uint32_t u32;
typedef uint64_t u64;
struct ddr_freq_residency { u32 freq; u64 residency; };
#include "window.h"
#include "mist_math.h"

#define U32_MAX UINT32_MAX
#define EINVAL 22
#define ERANGE 34
#define EAGAIN 11
#define EXPORT_SYMBOL_GPL(x)
#define MODULE_DESCRIPTION(x)
#define MODULE_LICENSE(x)
#define max(a,b) ((a) > (b) ? (a) : (b))
#define min_t(t,a,b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
struct minmax { u32 v; };
static u32 minmax_running_max(struct minmax *m, u32 win, u32 round, u32 v)
{
	assert(win == 10 && round);
	return m->v = max(m->v, v);
}
#include "matt.c"

int main(void)
{
	struct miwill_window w = {0};
	struct ddr_freq_residency old[] = {{1000, 50}, {2000, 100}};
	struct ddr_freq_residency now[] = {{1000, 60}, {2000, 130}};
	struct gflt_load_info v = {500, 300, 200, 40};
	struct matt_estimator s = {0};
	struct matt_sample p;
	int i;

	assert(miwill_accept(&w, 65535));
	assert(miwill_accept(&w, 1));
	assert(miwill_accept(&w, 0));
	assert(!miwill_accept(&w, 0));
	assert(!miwill_accept(&w, 65535));
	assert(miwill_accept(&w, 65));
	assert(!miwill_accept(&w, 1));
	assert(miwill_accept(&w, 2));
	assert(!miwill_accept(&w, 65 + 32768));
	for (i = 66; i < 132000; i++) {
		assert(miwill_accept(&w, i));
		assert(!miwill_accept(&w, i));
	}
	assert(residency_mhz(old, now, 2) == 1750);
	assert(!residency_mhz(old, old, 2));
	now[0].freq++;
	assert(!residency_mhz(old, now, 2));
	now[0].freq--;
	now[1].residency = 1;
	assert(!residency_mhz(old, now, 2));
	now[1].residency = UINT64_MAX;
	assert(!residency_mhz(old, now, 2));
	assert(calibrated(v, 10) == 260);
	assert(!calibrated(v, 20));
	v = (struct gflt_load_info){200, 120, 105, 11};
	assert(!calibrated(v, 10));
	v.ram_wait = 12;
	assert(calibrated(v, 10) == 108);
	v.ram_time = 0;
	assert(!calibrated(v, 0));
	v.ram_time = UINT64_MAX;
	assert(!calibrated(v, 99));

	annibale_matt_sent(&s, &p, UINT32_MAX - 499, false);
	assert(annibale_matt_ack(&s, &p, 500, 1000, 1, 0) == -ERANGE);
	assert(p.pending && !s.delivered);
	assert(!annibale_matt_ack(&s, &p, 500, 50, 10, 1));
	assert(s.rate == 10000 && s.rtt == 950 && s.lost == 1);
	assert(annibale_matt_ack(&s, &p, 510, 0, 1, 1) == -EINVAL);
	annibale_matt_sent(&s, &p, 520, true);
	assert(!annibale_matt_ack(&s, &p, 2520, 0, 1, 0));
	assert(s.round == 1 && s.rate == 10000 && s.min_rtt == 950);
	annibale_matt_sent(&s, &p, 2550, false);
	assert(!annibale_matt_ack(&s, &p, 3550, 0, 0x7fffffff, 0));
	assert(s.rate == UINT32_MAX);
	return 0;
}
