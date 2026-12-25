// SPDX-License-Identifier: GPL-2.0-only
/* Run with cc -std=c11 -Wall -Werror tests/memory_policy_test.c -o /tmp/memory-policy */
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include "../memory_policy.h"

int main(void)
{
	unsigned int user, aid;

	for (user = 0; user < 12; user++) {
		for (aid = 0; aid < PER_USER_RANGE; aid++) {
			unsigned int id = app_index(user * PER_USER_RANGE + aid);

			if (aid >= FIRST_APP_UID && aid < FIRST_APP_UID + TRACKED_APPS)
				assert(id == aid - FIRST_APP_UID);
			else
				assert(id >= TRACKED_APPS);
		}
	}
	assert(readaround_start(0, 128) == 0);
	assert(readaround_start(1, 128) == 0);
	assert(readaround_start(64, 128) == 0);
	assert(readaround_start(65, 128) == 1);
	assert(readaround_start(ULONG_MAX, 128) == ULONG_MAX - 64);
	assert(valid_pool_threshold(0, 0, 16384));
	assert(valid_pool_threshold(1, -1, 16384));
	assert(valid_pool_threshold(1, 16384, 16384));
	assert(!valid_pool_threshold(0, -1, 16384));
	assert(!valid_pool_threshold(1, INT_MIN, 16384));
	assert(!valid_pool_threshold(1, 16385, 16384));
	assert(!valid_pool_threshold(2, 10, 16384));
	assert(pool_minimum(21, 10, 20, 100, 25, 0, false) == 100);
	assert(pool_minimum(20, 10, 20, 100, 25, 0, false) == 25);
	assert(pool_minimum(11, 10, 20, 100, 25, 0, false) == 25);
	assert(pool_minimum(10, 10, 20, 100, 25, 0, false) == 10);
	assert(pool_minimum(9, 10, 20, 100, 25, 0, true) == 15);
	assert(pool_minimum(9, 10, 20, 100, 25, 1, false) == 80);
	return 0;
}
