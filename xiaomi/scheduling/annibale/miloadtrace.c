// SPDX-License-Identifier: GPL-2.0-only
/* Compute windowed load from two snapshots owned by the reader. */
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/time64.h>

#include "annibale_sched.h"

static int frame_delta(const struct annibale_runtime *old,
		       const struct annibale_runtime *now,
		       struct annibale_frame *frame)
{
	u64 elapsed, delta, peak = 0, sum = 0;
	unsigned int cpu, busiest = 0;

	if (old->generation != now->generation || old->uid != now->uid ||
	    now->time_ns <= old->time_ns)
		return -EAGAIN;
	elapsed = now->time_ns - old->time_ns;
	if (elapsed < NSEC_PER_MSEC || elapsed > NSEC_PER_SEC)
		return -EAGAIN;

	for (cpu = 0; cpu < ANNIBALE_CPUS; cpu++) {
		if (now->cpu_ns[cpu] < old->cpu_ns[cpu])
			return -EAGAIN;
		/* Late accounting can include the tail of the previous frame. */
		delta = min(now->cpu_ns[cpu] - old->cpu_ns[cpu], elapsed);
		sum += delta;
		if (delta > peak) {
			peak = delta;
			busiest = cpu;
		}
	}
	frame->generation = now->generation;
	frame->elapsed_ns = elapsed;
	frame->runtime_ns = sum;
	frame->cpu = busiest;
	frame->peak_permille = div64_u64(peak * 1000, elapsed);
	frame->total_permille = div64_u64(sum * 1000, elapsed);
	return 0;
}

int annibale_sample_frame(struct annibale_runtime *previous,
			  struct annibale_frame *frame)
{
	struct annibale_runtime now;
	int ret;

	if (!previous || !frame)
		return -EINVAL;
	ret = annibale_pkg_snapshot(&now);
	if (!ret)
		ret = frame_delta(previous, &now, frame);
	*previous = now;
	return ret;
}
EXPORT_SYMBOL_GPL(annibale_sample_frame);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale per-frame CPU load accounting");
