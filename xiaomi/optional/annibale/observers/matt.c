// SPDX-License-Identifier: GPL-2.0-only
/*
 * Delivery-rate part of the MATT transport, adapted from the sampling
 * rules in the GPL dada port (matt_rate.c and matt_cc.c) and tcp_rate.c.
 * This library does not register or intercept any socket protocol.
 */
#include <linux/errno.h>
#include <linux/module.h>
#include "matt.h"

void annibale_matt_sent(struct matt_estimator *s, struct matt_sample *packet,
			u32 now, bool app_limited)
{
	if (!s->active) {
		s->first_tx = now;
		s->stamp = now;
		s->active = true;
	}
	*packet = (struct matt_sample){
		.sent = now, .first_tx = s->first_tx, .stamp = s->stamp,
		.delivered = s->delivered, .pending = true,
		.app_limited = app_limited,
	};
}
EXPORT_SYMBOL_GPL(annibale_matt_sent);

int annibale_matt_ack(struct matt_estimator *s, struct matt_sample *packet,
		      u32 now, u32 delay, u32 acked, u32 lost)
{
	u32 flight, sent, received, interval, delivered, pps;
	u64 rate;

	if (!s->active || !packet->pending || !acked)
		return -EINVAL;
	flight = now - packet->sent;
	sent = packet->sent - packet->first_tx;
	received = now - packet->stamp;
	delivered = s->delivered + acked - packet->delivered;
	if (flight >= 0x80000000U || sent >= 0x80000000U ||
	    received >= 0x80000000U || !delivered || delivered >= 0x80000000U ||
	    delay >= flight || acked >= 0x80000000U)
		return -ERANGE;

	packet->pending = false;
	s->delivered += acked;
	s->lost += lost;
	s->stamp = now;
	if ((s32)(packet->sent - s->first_tx) >= 0)
		s->first_tx = packet->sent;
	s->rtt = flight - delay;
	if (!s->min_rtt || s->rtt < s->min_rtt)
		s->min_rtt = s->rtt;
	interval = max(sent, received);
	if (interval < s->min_rtt)
		return -EAGAIN;
	rate = (u64)delivered * 1000000 / interval;
	pps = min_t(u64, rate, U32_MAX);
	if (!packet->app_limited || pps >= s->rate) {
		s->round++;
		s->rate = minmax_running_max(&s->window, 10, s->round, pps);
	}
	return 0;
}
EXPORT_SYMBOL_GPL(annibale_matt_ack);

MODULE_DESCRIPTION("Annibale MATT send/ACK, loss and rate estimator library");
MODULE_LICENSE("GPL");
