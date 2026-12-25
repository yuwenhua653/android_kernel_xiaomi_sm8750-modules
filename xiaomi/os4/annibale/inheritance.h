/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_INHERITANCE_H
#define ANNIBALE_INHERITANCE_H
#include "policy.h"

/* Caller serializes all mutations. Opaque identity values are never dereferenced. */
struct os4_transfer {
	unsigned long transaction;
	unsigned long receiver;
	unsigned long long born;
	unsigned int level;
};

struct os4_transfers {
	struct os4_transfer slots[OS4_INFLIGHT];
	unsigned int count;
};

static inline struct os4_transfer *os4_find_transfer(struct os4_transfers *state,
						     unsigned long transaction)
{
	unsigned int i;

	if (!transaction || !state->count)
		return 0;
	for (i = 0; i < OS4_INFLIGHT; ++i)
		if (state->slots[i].transaction == transaction)
			return &state->slots[i];
	return 0;
}

static inline void os4_drop_transfer(struct os4_transfers *state, unsigned long transaction)
{
	struct os4_transfer *entry = os4_find_transfer(state, transaction);

	if (entry) {
		*entry = (struct os4_transfer){};
		state->count--;
	}
}

static inline int os4_queue_transfer(struct os4_transfers *state, unsigned long transaction,
				     unsigned int level)
{
	unsigned int i;

	if (!transaction)
		return 0;
	os4_drop_transfer(state, transaction);
	if (!os4_tier(level) || !os4_valid(QOS_BASE, level))
		return 0;
	for (i = 0; i < OS4_INFLIGHT; ++i) {
		if (state->slots[i].transaction)
			continue;
		state->slots[i].transaction = transaction;
		state->slots[i].level = level;
		state->count++;
		return 1;
	}
	return 0;
}

static inline void os4_receive(struct os4_transfers *state, unsigned long transaction,
			       unsigned long receiver, unsigned long long born)
{
	struct os4_transfer *entry = os4_find_transfer(state, transaction);

	if (entry && !entry->receiver) {
		entry->receiver = receiver;
		entry->born = born;
	}
}

static inline unsigned int os4_inherited(const struct os4_transfers *state,
					 unsigned long receiver, unsigned long long born)
{
	unsigned int i, level = 0;

	if (!state->count || !receiver)
		return 0;
	for (i = 0; i < OS4_INFLIGHT; ++i) {
		const struct os4_transfer *entry = &state->slots[i];

		if (entry->receiver == receiver && entry->born == born)
			level = os4_max(level, entry->level);
	}
	return level;
}
#endif
