/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_FRAME_POLICY_H
#define ANNIBALE_FRAME_POLICY_H
#define FRAME_WINDOW 5

struct frame_history {
	struct frame_point {
		u64 id, start;
		unsigned int interval;
		bool delayed;
	} ring[FRAME_WINDOW];
	unsigned int head, count, late, good;
	bool jank;
};

static inline void add_vsync(struct frame_history *h, u64 id, u64 start,
			     unsigned int interval, unsigned int gap)
{
	struct frame_point *last;
	unsigned int idx;
	bool delayed = false;

	if (h->count) {
		idx = (h->head + h->count - 1) % FRAME_WINDOW;
		last = &h->ring[idx];
		if (start <= last->start || last->id == id)
			return;
		delayed = start - last->start > last->interval + gap;
	}
	if (h->count == FRAME_WINDOW) {
		h->count--;
		h->head = (h->head + 1) % FRAME_WINDOW;
	}
	idx = (h->head + h->count++) % FRAME_WINDOW;
	h->ring[idx] = (struct frame_point){ id, start, interval, delayed };
	if (delayed)
		h->jank = true;
}

static inline void queue_frame(struct frame_history *h, u64 id, u64 time,
			       unsigned int limit, unsigned int recovery)
{
	unsigned int i, j;

	for (i = 0; i < h->count; i++) {
		struct frame_point *f = &h->ring[(h->head + i) % FRAME_WINDOW];

		if (f->id != id || time < f->start)
			continue;
		for (j = 0; j <= i; ++j) {
			struct frame_point *p = &h->ring[h->head];

			if (p->delayed || (j == i && time - p->start >= p->interval)) {
				h->good = 0;
				if (h->late <= limit)
					h->late++;
			} else {
				if (h->good < recovery)
					h->good++;
				if (h->good >= recovery)
					h->late = 0;
			}
			h->head = (h->head + 1) % FRAME_WINDOW;
			h->count--;
		}
		h->jank = f->delayed || (h->late > limit && h->good < recovery);
		return;
	}
}
#endif
