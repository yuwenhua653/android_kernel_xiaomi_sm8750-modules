// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <limits.h>
#include "../perf_policy.h"

int main(void)
{
	int previous, delta, minimum, maximum;

	for (previous = 0; previous <= 27; previous++)
		for (delta = -27; delta <= 32; delta++)
			for (minimum = 0; minimum <= 27; minimum++)
				for (maximum = 0; maximum <= 27; maximum++) {
					int level = perf_level(previous, delta, minimum, maximum);

					assert(level >= 0 && level <= 27);
					if (minimum <= maximum)
						assert(level >= minimum && level <= maximum);
				}

	assert(perf_target(0, ddr_map, 4, UINT_MAX) == 0);
	assert(perf_target(1200000, ddr_map, 4, UINT_MAX) == 0);
	assert(perf_target(1200001, ddr_map, 4, UINT_MAX) == 1708000);
	assert(perf_target(1500000, ddr_map, 4, UINT_MAX) == 2736000);
	assert(perf_target(1500001, ddr_map, 4, 3187000) == 3187000);
	assert(perf_target(1500001, ddr_map, 4, 3186999) == 0);
	assert(perf_target(1700001, l3_map, 4, 1689600) == 1689600);
	return 0;
}
