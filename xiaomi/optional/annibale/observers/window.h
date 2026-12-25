/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_WINDOW_H
#define ANNIBALE_WINDOW_H

/* RFC 1982 ordering, with a 64-packet replay window per logical link. */
struct miwill_window {
	u64 seen;
	u16 top;
};

static inline bool miwill_accept(struct miwill_window *w, u16 id)
{
	u16 forward = id - w->top;
	u16 past = w->top - id;

	if (!w->seen || (forward && forward < 0x8000)) {
		w->seen = forward >= 64 ? 1 : (w->seen << forward) | 1;
		w->top = id;
		return true;
	}
	if (past >= 64 || (w->seen & (1ULL << past)))
		return false;
	w->seen |= 1ULL << past;
	return true;
}
#endif
