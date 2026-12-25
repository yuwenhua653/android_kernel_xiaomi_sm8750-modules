// SPDX-License-Identifier: GPL-2.0-only
#include <linux/kernel.h>
#include <linux/module.h>

#include <linux/netfilter.h>
#include <linux/netfilter_ipv4.h>
#include <linux/ip.h>
#include <linux/udp.h>
#include <linux/icmp.h>

#include <net/ip.h>

#include "miicmpfilter.h"
#include "miicmpfilter_nl.h"

#define DRIVER_NAME "miicmpfilter"
#define DRIVER_VERSION "1.0"

static DEFINE_MUTEX(hook_lock);
static bool exiting;
static bool net_registered;

/* NF_INET_POST_ROUTING sees a locally generated unreachable message.
 * Both the outer and quoted IPv4 headers may have options, and the quoted
 * datagram may be truncated or non-linear.  Never modify or drop traffic.
 */
static unsigned int hook_func(void *priv, struct sk_buff *skb,
			      const struct nf_hook_state *state)
{
	struct iphdr outer_buf, inner_buf;
	const struct iphdr *outer, *inner;
	struct icmphdr icmp_buf;
	const struct icmphdr *icmp;
	struct udphdr udp_buf;
	const struct udphdr *udp;
	char addr[IP_MAX_LEN];
	const char *iface;
	int offset;

	if (!skb || !state->out)
		return NF_ACCEPT;
	iface = state->out->name;
	if (strcmp(iface, "wlan0") && strcmp(iface, "wlan1"))
		return NF_ACCEPT;

	offset = skb_network_offset(skb);
	if (offset < 0)
		return NF_ACCEPT;
	outer = skb_header_pointer(skb, offset, sizeof(outer_buf), &outer_buf);
	if (!outer || outer->version != 4 || outer->ihl < 5 ||
	    outer->protocol != IPPROTO_ICMP || (outer->frag_off & htons(IP_OFFSET)))
		return NF_ACCEPT;
	offset += outer->ihl * 4;
	icmp = skb_header_pointer(skb, offset, sizeof(icmp_buf), &icmp_buf);
	if (!icmp || icmp->type != ICMP_DEST_UNREACH)
		return NF_ACCEPT;
	offset += sizeof(*icmp);
	inner = skb_header_pointer(skb, offset, sizeof(inner_buf), &inner_buf);
	if (!inner || inner->version != 4 || inner->ihl < 5 ||
	    inner->protocol != IPPROTO_UDP || (inner->frag_off & htons(IP_OFFSET)))
		return NF_ACCEPT;
	offset += inner->ihl * 4;
	udp = skb_header_pointer(skb, offset, sizeof(udp_buf), &udp_buf);
	if (!udp)
		return NF_ACCEPT;

	snprintf(addr, sizeof(addr), "%pI4", &outer->saddr);
	send_nl_msg(ntohs(udp->dest), addr, iface);
	return NF_ACCEPT;
}

static struct nf_hook_ops miicmpfilter_hook[] = {
	{
		.hook = hook_func,
		.pf = PF_INET,
		.hooknum = NF_INET_POST_ROUTING,
		.priority = NF_IP_PRI_FIRST,
	},
};

/* Serialize OPEN/CLOSE with module teardown. The family must remain
 * available until all in-flight packet notifications have drained.
 */
int register_net_hook(void)
{
	int ret = 0;

	mutex_lock(&hook_lock);
	if (exiting) {
		ret = -ESHUTDOWN;
	} else if (!net_registered) {
		ret = nf_register_net_hooks(&init_net, miicmpfilter_hook,
					    ARRAY_SIZE(miicmpfilter_hook));
		if (!ret)
			net_registered = true;
	}
	mutex_unlock(&hook_lock);
	return ret;
}

void unregister_net_hook(void)
{
	mutex_lock(&hook_lock);
	if (net_registered) {
		nf_unregister_net_hooks(&init_net, miicmpfilter_hook,
					ARRAY_SIZE(miicmpfilter_hook));
		synchronize_net();
		net_registered = false;
	}
	mutex_unlock(&hook_lock);
}

static int __init miicmpfilter_module_init(void)
{
	return register_genl_family();
}

static void __exit miicmpfilter_module_exit(void)
{
	mutex_lock(&hook_lock);
	exiting = true;
	mutex_unlock(&hook_lock);
	unregister_net_hook();
	unregister_genl_family();
}

module_init(miicmpfilter_module_init);
module_exit(miicmpfilter_module_exit);
MODULE_LICENSE("GPL v2");
MODULE_AUTHOR("Deshou Lin <lindeshou@xiaomi.com>");
MODULE_DESCRIPTION("icmp unreach module using netfilter hooks");
MODULE_ALIAS_RTNL_LINK(DRIVER_NAME);
MODULE_VERSION(DRIVER_VERSION);
