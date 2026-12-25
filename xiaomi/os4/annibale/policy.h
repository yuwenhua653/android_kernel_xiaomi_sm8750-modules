/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_OS4_POLICY_H
#define ANNIBALE_OS4_POLICY_H

#define OS4_NR_GROUPS 20
#define OS4_MAX_BATCH 15
#define OS4_MAX_VIP 10
#define OS4_MAX_QOS 10
#define OS4_UTIL_SCALE 1024
#define OS4_MAX_FPS 240
#define OS4_TAGS 256
#define OS4_INFLIGHT 128

enum os4_field { GROUP, VIP_BASE, VIP_TEMP, QOS_BASE, NR_FIELDS };
struct os4_tag {
	unsigned int value[NR_FIELDS];
};

static inline unsigned int os4_max(unsigned int a, unsigned int b)
{
	return a > b ? a : b;
}

static inline int os4_valid(enum os4_field field, unsigned int value)
{
	switch (field) {
	case GROUP:
		return value < OS4_NR_GROUPS;
	case VIP_BASE:
	case VIP_TEMP:
		return value <= OS4_MAX_VIP;
	case QOS_BASE:
		return value <= OS4_MAX_QOS;
	default:
		return 0;
	}
}

static inline int os4_empty(const struct os4_tag *tag)
{
	unsigned int i;

	for (i = 0; i < NR_FIELDS; ++i)
		if (tag->value[i])
			return 0;
	return 1;
}

static inline unsigned int os4_tier(unsigned int qos)
{
	return qos > 6 ? 1 : (qos == 6 ? 2 : 0);
}

/* 0x2n is a supported user request for level n. Do not discard unknown flags. */
static inline int os4_decode_qos(unsigned int request)
{
	unsigned int flags = request & ~15U;
	unsigned int level = request & 15U;

	if ((flags && flags != 0x20) || !os4_valid(QOS_BASE, level))
		return -1;
	return level;
}

/* Never lower another client's request or exceed the policy's reference. */
static inline unsigned long os4_freq_floor(unsigned long util, unsigned long cap,
					  unsigned long ref, unsigned long previous,
					  unsigned int floor)
{
	unsigned long target;

	if (!cap || !ref || !floor || floor > OS4_UTIL_SCALE ||
	    util >= cap || cap > ~0UL / OS4_UTIL_SCALE ||
	    ref > ~0UL / OS4_UTIL_SCALE || util * OS4_UTIL_SCALE >= cap * floor)
		return previous;
	target = ref * floor / OS4_UTIL_SCALE;
	return target > previous ? target : previous;
}

static inline int os4_fast_io(int enabled, int handled, unsigned long delay,
			      int task_context, unsigned int tier)
{
	return enabled && !handled && !delay && task_context && (tier == 1 || tier == 2);
}
#endif
