// SPDX-License-Identifier: GPL-2.0-only
/*
 * HyperOS foreground network score counters for Annibale.
 * Derived from the public community reconstruction for Xiaomi Dada.
 * Only read packet data. Keep packet callbacks detached while disabled.
 */
#include <linux/netdevice.h>
#include <linux/netfilter.h>
#include <linux/sysctl.h>
#include <net/ip.h>
#include <net/ipv6.h>
#include <net/tcp.h>
#include <trace/hooks/net.h>
#include "miscore.h"

static_assert(sizeof(struct network_para_st) == 96);
static_assert(sizeof(struct miscore_report) == 388);

static DEFINE_MUTEX(control_lock);
static DEFINE_SPINLOCK(stats_lock);
static struct network_para_st links[MISCORE_MAX_LINK];
static struct miscore_apps apps;
static struct timer_list report_timer;
static struct ctl_table_header *sysctl_hdr;
static u32 client;
static int miscore_debug;
static int enabled;
static bool stopping;
static u32 period = 1000;

static bool is_foreground(u32 uid)
{
	unsigned int i;

	for (i = 0; i < apps.count; i++)
		if (apps.uids[i] == uid)
			return true;
	return false;
}

static struct network_para_st *lookup_link(u32 index)
{
	int i;

	for (i = 0; i < MISCORE_MAX_LINK; i++)
		if (links[i].if_index == index)
			return &links[i];
	return NULL;
}

static void update_rtt(struct network_para_st *p, u32 rtt)
{
	if (!rtt || p->rtt_count == U32_MAX)
		return;
	p->rtt = div_u64((u64)p->rtt_count * p->rtt + rtt, p->rtt_count + 1);
	p->rtt_count++;
}

static void update_downlink(struct network_para_st *p, u32 bytes, u32 seq,
			    u32 next, bool out_of_order, u32 elapsed)
{
	if (before(seq, next)) {
		p->downlink_tcp_retrans_packets++;
		p->downlink_tcp_retrans_bytes += bytes;
	} else if (seq == next && out_of_order && elapsed > 5) {
		if (elapsed > 50)
			p->downlink_tcp_ooo_very_bad_packets++;
		else if (elapsed > 25)
			p->downlink_tcp_ooo_bad_packets++;
		else
			p->downlink_tcp_ooo_normal_packets++;
		p->downlink_tcp_lost_packets++;
		p->downlink_tcp_lost_bytes += bytes;
	} else {
		p->downlink_tcp_normal_packets++;
		p->downlink_tcp_normal_bytes += bytes;
	}
}

static void account(u32 index, bool in, struct sock *sk, u32 bytes,
		    const struct tcphdr *th, bool has_data)
{
	struct network_para_st *p;
	struct tcp_sock *tp;
	u32 seq;

	if (!index || !sk || !sk_fullsock(sk) || !net_eq(sock_net(sk), &init_net))
		return;
	if (sk->sk_protocol != (th ? IPPROTO_TCP : IPPROTO_UDP))
		return;
	spin_lock_bh(&stats_lock);
	p = lookup_link(index);
	if (!p || !READ_ONCE(enabled) || !client)
		goto out;
	if (!is_foreground(__kuid_val(sk->sk_uid))) {
		if (in) {
			p->downlink_background_packets++;
			p->downlink_background_bytes += bytes;
		} else {
			p->uplink_background_packets++;
			p->uplink_background_bytes += bytes;
		}
		goto out;
	}
	if (!th) {
		if (in) {
			p->downlink_udp_packets++;
			p->downlink_udp_bytes += bytes;
		} else {
			p->uplink_udp_packets++;
			p->uplink_udp_bytes += bytes;
		}
		goto out;
	}
	if (th->rst || th->fin || !has_data)
		goto out;
	tp = tcp_sk(sk);
	seq = ntohl(th->seq);
	if (in) {
		update_downlink(p, bytes, seq, READ_ONCE(tp->rcv_nxt),
				READ_ONCE(tp->out_of_order_queue.rb_node) != NULL,
				(u32)jiffies - READ_ONCE(inet_csk(sk)->icsk_ack.lrcvtime));
	} else {
		if (before(seq, READ_ONCE(tp->snd_nxt))) {
			p->uplink_tcp_retrans_packets++;
			p->uplink_tcp_retrans_bytes += bytes;
		} else {
			p->uplink_tcp_normal_packets++;
			p->uplink_tcp_normal_bytes += bytes;
		}
		update_rtt(p, READ_ONCE(tp->srtt_us) >> 3);
	}
out:
	spin_unlock_bh(&stats_lock);
}

/* Count received UDP exactly where Android has selected the socket. A second
 * lookup in LOCAL_IN could invoke socket selection twice on a reuseport group.
 */
static void udp_input(void *unused, struct sk_buff *skb, struct sock *sk)
{
	int offset;

	if (!READ_ONCE(enabled) || !READ_ONCE(client))
		return;
	offset = skb_network_offset(skb);
	if (offset > 0 || offset < -65535)
		return;
	account(skb->skb_iif, true, sk, skb->len - offset, NULL, false);
}

static unsigned int observe(void *unused, struct sk_buff *skb,
			    const struct nf_hook_state *state)
{
	bool in = state->hook == NF_INET_LOCAL_IN;
	const struct net_device *dev = in ? state->in : state->out;
	struct tcphdr tcp;
	const struct tcphdr *th;
	int offset = skb_network_offset(skb);
	u8 proto;

	if (!dev || offset < 0 || !READ_ONCE(enabled) || !READ_ONCE(client))
		return NF_ACCEPT;
	if (state->pf == NFPROTO_IPV4) {
		struct iphdr buf;
		const struct iphdr *ip = skb_header_pointer(skb, offset, sizeof(buf), &buf);

		if (!ip || ip->version != 4 || ip->ihl < 5 || (ip->frag_off & htons(IP_OFFSET)))
			return NF_ACCEPT;
		proto = ip->protocol;
		offset += ip->ihl * 4;
	} else {
		struct ipv6hdr buf;
		const struct ipv6hdr *ip = skb_header_pointer(skb, offset, sizeof(buf), &buf);

		if (!ip || ip->version != 6)
			return NF_ACCEPT;
		proto = ip->nexthdr;
		offset += sizeof(*ip);
	}
	if (proto == IPPROTO_UDP && !in && skb->len >= offset + sizeof(struct udphdr))
		account(dev->ifindex, false, skb_to_full_sk(skb), skb->len, NULL, false);
	if (proto != IPPROTO_TCP)
		return NF_ACCEPT;
	th = skb_header_pointer(skb, offset, sizeof(tcp), &tcp);
	if (!th || th->doff < 5 || offset + th->doff * 4 > skb->len)
		return NF_ACCEPT;
	account(dev->ifindex, in, skb_to_full_sk(skb), skb->len, th,
		offset + th->doff * 4 < skb->len);
	return NF_ACCEPT;
}

static const struct nf_hook_ops hooks[] = {
	{ .hook = observe, .pf = NFPROTO_IPV4, .hooknum = NF_INET_LOCAL_IN, .priority = 1 },
	{ .hook = observe, .pf = NFPROTO_IPV4, .hooknum = NF_INET_POST_ROUTING, .priority = -1 },
	{ .hook = observe, .pf = NFPROTO_IPV6, .hooknum = NF_INET_LOCAL_IN, .priority = 1 },
	{ .hook = observe, .pf = NFPROTO_IPV6, .hooknum = NF_INET_POST_ROUTING, .priority = -1 },
};

static void reset_counters(struct network_para_st *p)
{
	u32 index = p->if_index;
	u32 rtt = p->rtt;

	memset(p, 0, sizeof(*p));
	p->if_index = index;
	p->rtt = rtt;
}

static void report(struct timer_list *timer)
{
	struct miscore_report data = {};
	u32 portid;
	int i, ret;

	spin_lock_bh(&stats_lock);
	if (!READ_ONCE(enabled)) {
		spin_unlock_bh(&stats_lock);
		return;
	}
	portid = client;
	for (i = 0; i < MISCORE_MAX_LINK; i++) {
		if (!links[i].if_index)
			continue;
		data.links[data.count++] = links[i];
		reset_counters(&links[i]);
	}
	spin_unlock_bh(&stats_lock);
	if (portid && data.count && portid == READ_ONCE(client)) {
		ret = miscore_send(&data, portid);
		if (READ_ONCE(miscore_debug))
			pr_info_ratelimited("miscore: %u links, report status %d\n", data.count, ret);
		if (ret == -ECONNREFUSED)
			miscore_client_closed(portid);
	}
	if (READ_ONCE(enabled) && READ_ONCE(client))
		mod_timer(timer, jiffies + msecs_to_jiffies(READ_ONCE(period)));
}

/* Must hold control_lock. No observer can change or drop a packet. */
static int set_enabled(bool value)
{
	int i, ret;

	if (enabled == value)
		return 0;
	if (value) {
		ret = register_trace_android_vh_udp_unicast_rcv_skb(udp_input, NULL);
		if (ret)
			return ret;
		ret = register_trace_android_vh_udp6_unicast_rcv_skb(udp_input, NULL);
		if (ret)
			goto undo_v4;
		ret = nf_register_net_hooks(&init_net, hooks, ARRAY_SIZE(hooks));
		if (ret)
			goto undo_v6;
		WRITE_ONCE(enabled, 1);
		return 0;
	}

	WRITE_ONCE(enabled, 0);
	timer_delete_sync(&report_timer);
	nf_unregister_net_hooks(&init_net, hooks, ARRAY_SIZE(hooks));
	synchronize_net();
	spin_lock_bh(&stats_lock);
	for (i = 0; i < MISCORE_MAX_LINK; i++)
		reset_counters(&links[i]);
	spin_unlock_bh(&stats_lock);
	ret = 0;
undo_v6:
	unregister_trace_android_vh_udp6_unicast_rcv_skb(udp_input, NULL);
undo_v4:
	unregister_trace_android_vh_udp_unicast_rcv_skb(udp_input, NULL);
	tracepoint_synchronize_unregister();
	return ret;
}

static int set_apps(const void *payload, size_t len)
{
	struct miscore_apps next = {};
	unsigned int i;

	if (len < sizeof(next.count) || len > sizeof(next))
		return -EINVAL;
	memcpy(&next, payload, len);
	if (next.count > MISCORE_MAX_APP || len < sizeof(u32) * (next.count + 1))
		return -EINVAL;
	for (i = 0; i < next.count; i++)
		if (next.uids[i] > INT_MAX)
			return -EINVAL;
	spin_lock_bh(&stats_lock);
	apps = next;
	spin_unlock_bh(&stats_lock);
	return 0;
}

static int edit_link(u32 index, bool add)
{
	struct network_para_st *p;
	int ret = 0;

	if (!index || index > INT_MAX)
		return -EINVAL;
	rcu_read_lock();
	spin_lock_bh(&stats_lock);
	p = lookup_link(index);
	if (!add) {
		if (p)
			memset(p, 0, sizeof(*p));
	} else if (!p) {
		if (!dev_get_by_index_rcu(&init_net, index)) {
			ret = -ENODEV;
			goto out;
		}
		p = lookup_link(0);
		if (!p) {
			ret = -ENOSPC;
			goto out;
		}
		p->if_index = index;
	}
out:
	spin_unlock_bh(&stats_lock);
	rcu_read_unlock();
	return ret;
}

static int on_device(struct notifier_block *nb, unsigned long event, void *data)
{
	struct net_device *dev = netdev_notifier_info_to_dev(data);

	if (event == NETDEV_UNREGISTER && net_eq(dev_net(dev), &init_net))
		edit_link(dev->ifindex, false);
	return NOTIFY_DONE;
}

static struct notifier_block device_notifier = {
	.notifier_call = on_device,
};

static void arm_report(void)
{
	if (enabled && READ_ONCE(client))
		mod_timer(&report_timer, jiffies + msecs_to_jiffies(period));
}

int miscore_update(u16 type, const void *payload, size_t len, u32 portid)
{
	struct miscore_link_cmd link;
	u32 value;
	int ret = -EINVAL;
	bool restart;

	if (!payload || !portid || len < sizeof(value))
		return -EINVAL;
	memcpy(&value, payload, sizeof(value));
	mutex_lock(&control_lock);
	if (stopping) {
		ret = -ESHUTDOWN;
		goto out;
	}
	switch (type) {
	case MISCORE_NL_ATTR_ENABLE:
		if (len == sizeof(value) && value <= 1)
			ret = set_enabled(value);
		break;
	case MISCORE_NL_ATTR_APP:
		ret = set_apps(payload, len);
		break;
	case MISCORE_NL_ATTR_LINK:
		if (len != sizeof(link))
			break;
		memcpy(&link, payload, sizeof(link));
		if (link.add <= 1)
			ret = edit_link(link.index, link.add);
		break;
	case MISCORE_NL_ATTR_PERIOD:
		if (len == sizeof(value) && value >= 10 && value <= 60000) {
			WRITE_ONCE(period, value);
			ret = 0;
		}
		break;
	}
	if (!ret) {
		spin_lock_bh(&stats_lock);
		restart = client != portid;
		WRITE_ONCE(client, portid);
		spin_unlock_bh(&stats_lock);
		if (restart || type == MISCORE_NL_ATTR_ENABLE || type == MISCORE_NL_ATTR_PERIOD)
			arm_report();
	}
out:
	mutex_unlock(&control_lock);
	return ret;
}

void miscore_client_closed(u32 portid)
{
	spin_lock_bh(&stats_lock);
	if (client && client == portid) {
		WRITE_ONCE(client, 0);
		memset(&apps, 0, sizeof(apps));
		memset(links, 0, sizeof(links));
	}
	spin_unlock_bh(&stats_lock);
}

static int proc_enable(struct ctl_table *table, int write, void *buffer,
		       size_t *lenp, loff_t *ppos)
{
	struct ctl_table local = *table;
	int value = READ_ONCE(enabled);
	int ret;

	local.data = &value;
	ret = proc_dointvec_minmax(&local, write, buffer, lenp, ppos);
	if (ret || !write)
		return ret;
	mutex_lock(&control_lock);
	ret = stopping ? -ESHUTDOWN : set_enabled(value);
	if (!ret)
		arm_report();
	mutex_unlock(&control_lock);
	return ret;
}

static struct ctl_table score_table[] = {
	{
		.procname = "miscore_enable",
		.mode = 0600,
		.data = &enabled,
		.maxlen = sizeof(enabled),
		.proc_handler = proc_enable,
		.extra1 = SYSCTL_ZERO,
		.extra2 = SYSCTL_ONE,
	},
	{
		.procname = "miscore_debug",
		.mode = 0600,
		.data = &miscore_debug,
		.maxlen = sizeof(miscore_debug),
		.proc_handler = proc_dointvec_minmax,
		.extra1 = SYSCTL_ZERO,
		.extra2 = SYSCTL_ONE,
	},
};

static void stop(void)
{
	mutex_lock(&control_lock);
	stopping = true;
	set_enabled(false);
	timer_shutdown_sync(&report_timer);
	mutex_unlock(&control_lock);
}

static int __init miscore_init(void)
{
	int ret;

	timer_setup(&report_timer, report, 0);
	ret = register_netdevice_notifier_net(&init_net, &device_notifier);
	if (ret)
		return ret;
	ret = miscore_nl_init();
	if (ret)
		goto undo_netdev;
	sysctl_hdr = register_net_sysctl(&init_net, "net/miscore", score_table);
	if (sysctl_hdr)
		return 0;
	ret = -ENOMEM;
	stop();
	miscore_nl_exit();
undo_netdev:
	unregister_netdevice_notifier_net(&init_net, &device_notifier);
	return ret;
}

static void __exit miscore_exit(void)
{
	stop();
	unregister_net_sysctl_table(sysctl_hdr);
	miscore_nl_exit();
	unregister_netdevice_notifier_net(&init_net, &device_notifier);
}

module_init(miscore_init);
module_exit(miscore_exit);
MODULE_LICENSE("GPL v2");
MODULE_AUTHOR("Wei Liu <liuwei91@xiaomi.com>");
MODULE_DESCRIPTION("module for xiaomi net score");
