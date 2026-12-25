/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _ANNIBALE_SCHED_H
#define _ANNIBALE_SCHED_H

#include <linux/types.h>

/* Annibale has eight CPUs. Never index a sample with a foreign CPU ID. */
#define ANNIBALE_CPUS	8

struct annibale_runtime {
	u64 generation;
	u64 time_ns;
	u64 cpu_ns[ANNIBALE_CPUS];
	int uid;
};

struct annibale_frame {
	u64 generation;
	u64 elapsed_ns;
	u64 runtime_ns;
	u32 cpu;
	u32 peak_permille;
	u32 total_permille;
};

int annibale_pkg_snapshot(struct annibale_runtime *snapshot);
int annibale_sample_frame(struct annibale_runtime *previous,
			  struct annibale_frame *frame);
int annibale_request_boost(u64 generation, unsigned int cpu);

#endif
