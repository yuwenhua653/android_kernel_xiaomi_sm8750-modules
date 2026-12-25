/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_MEMORY_POLICY_H
#define ANNIBALE_MEMORY_POLICY_H

#define FIRST_APP_UID 10000U
#define PER_USER_RANGE 100000U
#define TRACKED_APPS 512U

/* Return an out-of-range index for system UIDs, including secondary users. */
static inline unsigned int app_index(unsigned int uid)
{
	unsigned int aid = uid % PER_USER_RANGE;

	return aid < FIRST_APP_UID ? TRACKED_APPS : aid - FIRST_APP_UID;
}

static inline unsigned long readaround_start(unsigned long offset, unsigned int pages)
{
	return offset > pages / 2 ? offset - pages / 2 : 0;
}

static inline bool valid_pool_threshold(int id, int mb, unsigned long max_mb)
{
	if (id != 0 && id != 1)
		return false;
	if (mb < 0)
		return id == 1 && mb == -1;
	return (unsigned long)mb <= max_mb;
}

static inline int pool_minimum(unsigned long avail, unsigned long low,
			       unsigned long direct, int capacity, int direct_mark,
			       int order, bool server)
{
	if (avail > direct && avail > low)
		return capacity;
	if (avail > low)
		return direct_mark;
	if (order)
		return capacity * 4 / 5;
	return capacity * (server ? 15 : 10) / 100;
}

#endif
