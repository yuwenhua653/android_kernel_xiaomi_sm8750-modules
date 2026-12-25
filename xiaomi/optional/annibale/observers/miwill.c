// SPDX-License-Identifier: GPL-2.0-only
/*
 * Two-port MiWiLL redundancy data path. Only explicit RTNL links and ports.
 * Frame format based on the GPL dash driver (see ../README.md).
 */
#include <asm/unaligned.h>
#include <linux/etherdevice.h>
#include <linux/if_arp.h>
#include <linux/module.h>
#include <net/rtnetlink.h>
#include "window.h"

#define MIWILL_PROTO 0xeee1
#define EXTRA 8

struct link_port {
	struct net_device __rcu *lower;
	struct packet_type tap;
	struct net_device *upper;
};

struct miwill {
	struct link_port ports[2];
	spinlock_t lock;
	atomic_t tx;
	struct miwill_window window;
	unsigned long last;
	u8 gateway[ETH_ALEN];
};

static struct rtnl_link_ops link_ops;

static int receive(struct sk_buff *skb, struct net_device *lower,
		   struct packet_type *tap, struct net_device *orig)
{
	struct link_port *port = container_of(tap, struct link_port, tap);
	struct net_device *dev = port->upper;
	struct miwill *mi = netdev_priv(dev);
	unsigned long now = jiffies;
	bool accept;
	u16 id;
	unsigned int len;
	int ret;

	skb = skb_share_check(skb, GFP_ATOMIC);
	if (!skb)
		return NET_RX_DROP;
	if (!netif_running(dev) || !pskb_may_pull(skb, EXTRA) ||
	    skb_headroom(skb) < ETH_HLEN || skb_mac_header(skb) != skb->data - ETH_HLEN ||
	    skb->data[0] != 0x11 || skb->data[1] ||
	    !ether_addr_equal(eth_hdr(skb)->h_source, mi->gateway) ||
	    memcmp(skb->data + 4, dev->dev_addr + 4, 2) ||
	    get_unaligned_be16(skb->data + 6) == MIWILL_PROTO)
		goto drop;
	if (skb_cow_head(skb, ETH_HLEN))
		goto drop;
	id = get_unaligned_be16(skb->data + 2);
	spin_lock_bh(&mi->lock);
	if (time_after(now, mi->last + HZ))
		mi->window.seen = 0;
	accept = miwill_accept(&mi->window, id);
	if (accept)
		mi->last = now;
	spin_unlock_bh(&mi->lock);
	if (!accept)
		goto drop;
	/* Keep the inner ethertype. Replace both outer MACs for the upper. */
	skb_push(skb, ETH_HLEN - EXTRA);
	ether_addr_copy(skb->data, dev->dev_addr);
	ether_addr_copy(skb->data + ETH_ALEN, mi->gateway);
	skb->ip_summed = CHECKSUM_NONE;
	skb->pkt_type = PACKET_HOST;
	skb_clear_hash(skb);
	len = skb->len - ETH_HLEN;
	ret = dev_forward_skb(dev, skb);
	if (ret == NET_RX_SUCCESS)
		dev_sw_netstats_rx_add(dev, len);
	return ret;
drop:
	kfree_skb(skb);
	return NET_RX_DROP;
}

static netdev_tx_t transmit(struct sk_buff *skb, struct net_device *dev)
{
	struct miwill *mi = netdev_priv(dev);
	u16 seq = atomic_inc_return(&mi->tx);
	int n;
	bool sent = false;

	if (!pskb_may_pull(skb, ETH_HLEN) || skb_is_gso(skb) ||
	    (skb->ip_summed == CHECKSUM_PARTIAL && skb_checksum_help(skb)))
		goto done;
	rcu_read_lock();
	for (n = 0; n < ARRAY_SIZE(mi->ports); n++) {
		struct net_device *lower = rcu_dereference(mi->ports[n].lower);
		struct sk_buff *copy;
		u8 *p;

		if (!lower || !netif_running(lower) || !netif_carrier_ok(lower) ||
		    skb->len + EXTRA > READ_ONCE(lower->mtu) + ETH_HLEN)
			continue;
		copy = skb_copy_expand(skb, LL_RESERVED_SPACE(lower) + EXTRA,
				       lower->needed_tailroom, GFP_ATOMIC);
		if (!copy)
			continue;
		p = skb_push(copy, EXTRA);
		ether_addr_copy(p, mi->gateway);
		ether_addr_copy(p + ETH_ALEN, lower->dev_addr);
		put_unaligned_be16(MIWILL_PROTO, p + 12);
		p[14] = 0x11;
		p[15] = 0;
		put_unaligned_be16(seq, p + 16);
		memcpy(p + 18, dev->dev_addr + 4, 2);
		skb_reset_mac_header(copy);
		copy->protocol = htons(MIWILL_PROTO);
		skb_set_queue_mapping(copy, 0);
		copy->dev = lower;
		if (!net_xmit_eval(dev_queue_xmit(copy)))
			sent = true;
	}
	rcu_read_unlock();
done:
	if (sent) {
		dev_sw_netstats_tx_add(dev, 1, skb->len);
		consume_skb(skb);
	} else {
		DEV_STATS_INC(dev, tx_dropped);
		dev_kfree_skb_any(skb);
	}
	return NETDEV_TX_OK;
}

/* All port changes and notification handlers run under RTNL. */
static void refresh_carrier(struct net_device *dev, unsigned int mtu)
{
	struct miwill *mi = netdev_priv(dev);
	int i;

	for (i = 0; i < ARRAY_SIZE(mi->ports); i++) {
		struct net_device *lower = rtnl_dereference(mi->ports[i].lower);

		if (lower && netif_running(lower) && netif_carrier_ok(lower) &&
		    lower->mtu >= mtu + EXTRA) {
			netif_carrier_on(dev);
			return;
		}
	}
	netif_carrier_off(dev);
}

static int change_mtu(struct net_device *dev, int mtu)
{
	WRITE_ONCE(dev->mtu, mtu);
	refresh_carrier(dev, mtu);
	return 0;
}

static int attach(struct net_device *dev, struct net_device *lower,
		  struct netlink_ext_ack *ack)
{
	struct miwill *mi = netdev_priv(dev);
	int i, ret;

	if (lower->type != ARPHRD_ETHER || lower->rtnl_link_ops == &link_ops ||
	    dev_net(dev) != dev_net(lower) || lower->mtu < dev->mtu + EXTRA)
		return -EINVAL;
	for (i = 0; i < ARRAY_SIZE(mi->ports); i++) {
		struct link_port *p = &mi->ports[i];

		if (rtnl_dereference(p->lower))
			continue;
		ret = netdev_master_upper_dev_link(lower, dev, NULL, NULL, ack);
		if (ret)
			return ret;
		p->upper = dev;
		p->tap = (struct packet_type){ .type = htons(MIWILL_PROTO),
					       .dev = lower, .func = receive };
		dev_add_pack(&p->tap);
		rcu_assign_pointer(p->lower, lower);
		refresh_carrier(dev, dev->mtu);
		return 0;
	}
	return -ENOSPC;
}

static int detach(struct net_device *dev, struct net_device *lower)
{
	struct miwill *mi = netdev_priv(dev);
	int i;

	for (i = 0; i < ARRAY_SIZE(mi->ports); i++) {
		struct link_port *p = &mi->ports[i];

		if (rtnl_dereference(p->lower) != lower)
			continue;
		rcu_assign_pointer(p->lower, NULL);
		dev_remove_pack(&p->tap);
		netdev_upper_dev_unlink(lower, dev);
		refresh_carrier(dev, dev->mtu);
		return 0;
	}
	return -ENOENT;
}

static void uninit(struct net_device *dev)
{
	struct miwill *mi = netdev_priv(dev);
	int i;

	for (i = 0; i < ARRAY_SIZE(mi->ports); i++) {
		struct net_device *p = rtnl_dereference(mi->ports[i].lower);

		if (p)
			detach(dev, p);
	}
}

static int notify(struct notifier_block *nb, unsigned long event, void *data)
{
	struct net_device *lower = netdev_notifier_info_to_dev(data), *dev;

	switch (event) {
	case NETDEV_UNREGISTER:
	case NETDEV_CHANGE:
	case NETDEV_UP:
	case NETDEV_DOWN:
	case NETDEV_CHANGEMTU:
		dev = netdev_master_upper_dev_get(lower);
		if (!dev || dev->rtnl_link_ops != &link_ops)
			break;
		if (event == NETDEV_UNREGISTER)
			detach(dev, lower);
		else
			refresh_carrier(dev, dev->mtu);
		break;
	}
	return NOTIFY_DONE;
}

static struct notifier_block notifier = { .notifier_call = notify };
static const struct net_device_ops ops = {
	.ndo_change_mtu = change_mtu,
	.ndo_add_slave = attach, .ndo_del_slave = detach, .ndo_uninit = uninit,
	.ndo_start_xmit = transmit, .ndo_get_stats64 = dev_get_tstats64,
};

static void setup(struct net_device *dev)
{
	struct miwill *mi = netdev_priv(dev);

	ether_setup(dev);
	spin_lock_init(&mi->lock);
	eth_hw_addr_random(dev);
	dev->netdev_ops = &ops;
	dev->pcpu_stat_type = NETDEV_PCPU_STAT_TSTATS;
	dev->needs_free_netdev = true;
	dev->mtu = dev->max_mtu = ETH_DATA_LEN - EXTRA;
	dev->needed_headroom = EXTRA;
	netif_carrier_off(dev);
}

static int newlink(struct net *src, struct net_device *dev, struct nlattr *tb[],
		   struct nlattr *data[], struct netlink_ext_ack *ack)
{
	struct miwill *mi = netdev_priv(dev);

	if (!data || !data[1] || nla_len(data[1]) != ETH_ALEN ||
	    !is_valid_ether_addr(nla_data(data[1])) ||
	    !is_valid_ether_addr(dev->dev_addr))
		return -EINVAL;
	ether_addr_copy(mi->gateway, nla_data(data[1]));
	return register_netdevice(dev);
}

static const struct nla_policy policy[2] = { [1] = NLA_POLICY_ETH_ADDR };
static struct rtnl_link_ops link_ops = {
	.kind = "miwill", .priv_size = sizeof(struct miwill),
	.setup = setup, .newlink = newlink, .maxtype = 1, .policy = policy,
};

static int __init miwill_init(void)
{
	int ret = register_netdevice_notifier(&notifier);

	if (ret)
		return ret;
	ret = rtnl_link_register(&link_ops);
	if (ret)
		unregister_netdevice_notifier(&notifier);
	return ret;
}

static void __exit miwill_exit(void)
{
	rtnl_link_unregister(&link_ops);
	unregister_netdevice_notifier(&notifier);
}

module_init(miwill_init);
module_exit(miwill_exit);
MODULE_ALIAS_RTNL_LINK("miwill");
MODULE_DESCRIPTION("Annibale dual-port MiWiLL redundancy data path");
MODULE_LICENSE("GPL");
