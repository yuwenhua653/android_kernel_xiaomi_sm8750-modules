/* SPDX-License-Identifier: GPL-2.0 */
#ifndef _MISCORE_H
#define _MISCORE_H
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/string.h>
#include <linux/spinlock.h>
#include <linux/timer.h>
#include <linux/jiffies.h>
#include <net/netlink.h>
#include <net/genetlink.h>

#define MISCORE_MAX_LINK	4
#define MISCORE_MAX_APP		4
#define MISCORE_NL_CMD		1
#define MISCORE_NL_ATTR_ENABLE	1
#define MISCORE_NL_ATTR_APP	2
#define MISCORE_NL_ATTR_LINK	3
#define MISCORE_NL_ATTR_PERIOD	4
#define MISCORE_NL_ATTR_LINKINFO	5
#define MISCORE_NL_MSG_LINKINFO	2

/* counters of one link (96 bytes, sent to user space as is) */
struct network_para_st {
	u32 if_index;
	u32 rtt;
	u32 rtt_count;
	u32 uplink_tcp_normal_packets;
	u32 uplink_tcp_normal_bytes;
	u32 uplink_tcp_retrans_packets;
	u32 uplink_tcp_retrans_bytes;
	u32 uplink_udp_packets;
	u32 uplink_udp_bytes;
	u32 uplink_background_packets;
	u32 uplink_background_bytes;
	u32 downlink_tcp_normal_packets;
	u32 downlink_tcp_normal_bytes;
	u32 downlink_tcp_lost_packets;
	u32 downlink_tcp_lost_bytes;
	u32 downlink_tcp_retrans_packets;
	u32 downlink_tcp_retrans_bytes;
	u32 downlink_tcp_ooo_normal_packets;
	u32 downlink_tcp_ooo_bad_packets;
	u32 downlink_tcp_ooo_very_bad_packets;
	u32 downlink_udp_packets;
	u32 downlink_udp_bytes;
	u32 downlink_background_packets;
	u32 downlink_background_bytes;
};

struct miscore_report {
	u32 count;
	struct network_para_st links[MISCORE_MAX_LINK];
};

struct miscore_apps {
	u32 count;
	u32 uids[MISCORE_MAX_APP];
};

struct miscore_link_cmd {
	u32 index;
	u32 add;
};

int miscore_nl_init(void);
void miscore_nl_exit(void);
int miscore_send(const struct miscore_report *report, u32 portid);
int miscore_update(u16 type, const void *payload, size_t len, u32 portid);
void miscore_client_closed(u32 portid);

#endif
