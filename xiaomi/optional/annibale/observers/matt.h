/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_MATT_H
#define ANNIBALE_MATT_H
#include <linux/types.h>
#include <linux/win_minmax.h>

/* Caller owns and serializes one state per outbound flow. Send timestamps
 * and ACK delays use microseconds, with unsigned wrap and a half-range limit.
 */
struct matt_estimator {
	struct minmax window;
	u32 delivered, stamp, first_tx, min_rtt, rate, round;
	u32 lost, rtt;
	bool active;
};

struct matt_sample {
	u32 sent, first_tx, stamp, delivered;
	bool pending, app_limited;
};

void annibale_matt_sent(struct matt_estimator *s, struct matt_sample *packet,
			u32 now, bool app_limited);
int annibale_matt_ack(struct matt_estimator *s, struct matt_sample *packet,
		      u32 now, u32 delay, u32 acked, u32 lost);
#endif
