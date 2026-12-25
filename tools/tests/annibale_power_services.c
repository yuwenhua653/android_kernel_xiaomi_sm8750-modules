// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint64_t u64;
#include "power_policy.h"
#include "frame_policy.h"

static void test_limits(void)
{
	unsigned int rates[POWER_CPUS], before[POWER_CPUS];
	const char valid[] = "cpu0 40% cpu6 90\n";
	const char *invalid[] = {
		"", "  ", "cpu0", "cpu0  ", "cpu 1", "cpu-1 5", "cpu0 -4",
		"cpu8 50", "cpu0 20 cpu0 50", "cpu6 10 cpu7 101", "cpu0 0\nBAD",
		"cpu6 30%s", "cpu0 9999999999999999999999999999999999999",
	};
	char long_input[LIMIT_LENGTH] = {0};

	assert(!parse_limits(valid, sizeof(valid) - 1, rates));
	assert(rates[0] == 40 && rates[1] == 100 && rates[6] == 90 && rates[7] == 100);
	memcpy(before, rates, sizeof(rates));
	for (unsigned int i = 0; i < sizeof(invalid) / sizeof(*invalid); ++i) {
		assert(parse_limits(invalid[i], strlen(invalid[i]), rates) < 0);
		assert(!memcmp(before, rates, sizeof(rates)));
	}
	assert(parse_limits(valid, sizeof(valid), rates) < 0);
	assert(parse_limits(long_input, sizeof(long_input), rates) < 0);
	for (unsigned int count = 1; count <= 4096; ++count) {
		assert(cap_index(count, 0) == count - 1);
		assert(!cap_index(count, 100));
		for (int r = 1; r <= 100; ++r) {
			assert(cap_index(count, r) < count);
			assert(cap_index(count, r) <= cap_index(count, r - 1));
		}
	}
}

static void test_frame_history(void)
{
	struct frame_history h = {0};
	u64 stamp = 1000000;

	add_vsync(&h, 1, stamp, 16667, 10000);
	queue_frame(&h, 1, stamp - 1, 0, 3);
	queue_frame(&h, 404, stamp + 1, 0, 3);
	assert(h.count == 1 && !h.jank);
	queue_frame(&h, 1, stamp + 16667, 0, 3);
	assert(h.jank && h.count == 0);
	for (int i = 0; i < 3; i++) {
		stamp += 16667;
		add_vsync(&h, i + 2, stamp, 16667, 10000);
		queue_frame(&h, i + 2, stamp + 1, 0, 3);
		assert(h.jank == (i < 2));
	}
	for (unsigned int i = 0; i < 100000; i++) {
		stamp += 8333;
		add_vsync(&h, i, stamp, 8333, 10000);
		assert(h.count <= FRAME_WINDOW && h.head < FRAME_WINDOW);
	}
	assert(h.count == FRAME_WINDOW && !h.jank);
	add_vsync(&h, 100000, stamp + 18334, 8333, 10000);
	assert(h.jank);
	queue_frame(&h, 100000, stamp + 18335, 0, 3);
	assert(!h.count && h.jank);
}

int main(void)
{
	test_limits();
	test_frame_history();
	puts("PASS: CPU caps, invalid input rollback, bounded frame history and recovery");
	return 0;
}
