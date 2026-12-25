// SPDX-License-Identifier: GPL-2.0-only
/*
 * minet: xiaomi network engine.
 */
#include <linux/hashtable.h>
#include <linux/ip.h>
#include <linux/module.h>
#include <linux/netfilter_ipv4.h>
#include <linux/workqueue.h>
#include <net/ip.h>
#include <net/ipv6.h>
#include <linux/netfilter.h>
#include <net/netfilter/nf_conntrack.h>

#include "minet_debug.h"
#include "minet_nl.h"
#include "minet_tc.h"

#define DRV_NAME "minet"
#define DRV_VERSION "1.0"

typedef struct _flow_id {
	u8 protocol;
	u16 family;
	u16 dest_port;
	u16 src_port;
	union {
		struct in6_addr ip6_addr;
		__be32 ip4_addr;
	} dest_addr;
	union {
		struct in6_addr ip6_addr;
		__be32 ip4_addr;
	} src_addr;
} flow_id;

typedef struct _flow_stat {
	u32 in_pkt;
	u32 in_len;
	u32 out_pkt;
	u32 out_len;
} flow_stat;

#define NL_SET_APP			1
#define NL_NOTIFY_APP_FLOW	1

typedef struct _set_app {
	u16 type;

	u16 opt; // 1:add; 2:del; 3:clear;
	u32 cnt;
	u32 uid[];
} set_app;

typedef struct _app_flow_info {
	flow_id id;
	flow_stat stat;
} app_flow_info;

typedef struct _notify_flow {
	u16 type;

	u32 uid;
	u16 cnt;
	app_flow_info afi[];
} notify_flow;

/* Keep the Xiaomi wire format stable. One bounded report per tracked UID. */
static_assert(sizeof(flow_id) == 40);
static_assert(sizeof(app_flow_info) == 56);
static_assert(offsetof(notify_flow, afi) == 12);
#define MAX_APPS 128
#define MAX_FLOWS 128

struct minet_app {
	struct hlist_node node;
	notify_flow *report;
};

static DEFINE_HASHTABLE(apps, 6);
static unsigned int app_count;
static DEFINE_SPINLOCK(flow_lock);
static DEFINE_MUTEX(app_mutex);

static struct minet_app *find_app(u32 uid)
{
	struct minet_app *app;

	hash_for_each_possible(apps, app, node, uid)
		if (app->report->uid == uid)
			return app;
	return NULL;
}

static void remove_app(struct minet_app *app)
{
	spin_lock_bh(&flow_lock);
	hash_del(&app->node);
	WRITE_ONCE(app_count, app_count - 1);
	spin_unlock_bh(&flow_lock);
	kfree(app->report);
	kfree(app);
}

static void clear_app(void)
{
	struct minet_app *app;
	struct hlist_node *tmp;
	int bucket;

	hash_for_each_safe(apps, bucket, tmp, app, node)
		remove_app(app);
}

/* Prepare additions before publishing, so an allocation failure never
 * leaves a partially applied command. app_mutex protects table membership.
 */
static int add_apps(const set_app *sa)
{
	HLIST_HEAD(pending);
	struct minet_app *app;
	struct hlist_node *tmp;
	unsigned int i, n = 0;
	int ret = 0;

	for (i = 0; i < sa->cnt; i++) {
		if (find_app(sa->uid[i]))
			continue;
		hlist_for_each_entry(app, &pending, node)
			if (app->report->uid == sa->uid[i])
				break;
		if (app)
			continue;
		if (app_count + n >= MAX_APPS) {
			ret = -ENOSPC;
			break;
		}
		app = kzalloc(sizeof(*app), GFP_KERNEL);
		if (!app) {
			ret = -ENOMEM;
			break;
		}
		app->report = kzalloc(struct_size(app->report, afi, MAX_FLOWS), GFP_KERNEL);
		if (!app->report) {
			kfree(app);
			ret = -ENOMEM;
			break;
		}
		app->report->uid = sa->uid[i];
		app->report->type = NL_NOTIFY_APP_FLOW;
		hlist_add_head(&app->node, &pending);
		n++;
	}
	spin_lock_bh(&flow_lock);
	hlist_for_each_entry_safe(app, tmp, &pending, node) {
		hlist_del(&app->node);
		if (ret) {
			kfree(app->report);
			kfree(app);
		} else {
			hash_add(apps, &app->node, app->report->uid);
			WRITE_ONCE(app_count, app_count + 1);
		}
	}
	spin_unlock_bh(&flow_lock);
	return ret;
}

int minet_set_app(const void *arg, int len)
{
	const set_app *sa = arg;
	struct minet_app *app;
	unsigned int i;
	int ret = 0;

	if (!sa || len < (int)sizeof(*sa) || sa->type != NL_SET_APP ||
	    sa->cnt > MAX_APPS || struct_size(sa, uid, sa->cnt) > len)
		return -EINVAL;

	mutex_lock(&app_mutex);
	switch (sa->opt) {
	case 1:
		ret = add_apps(sa);
		break;
	case 2:
		for (i = 0; i < sa->cnt; i++) {
			app = find_app(sa->uid[i]);
			if (app)
				remove_app(app);
		}
		break;
	case 3:
		clear_app();
		break;
	default:
		ret = -EINVAL;
	}
	mutex_unlock(&app_mutex);
	return ret;
}

static void report_work(struct work_struct *work);
static DECLARE_DELAYED_WORK(monitor, report_work);

static void report_work(struct work_struct *work)
{
	struct minet_app *app;
	notify_flow *msg;
	size_t len;
	int bucket;

	mutex_lock(&app_mutex);
	if (!app_count)
		goto done;
	msg = kmalloc(struct_size(msg, afi, MAX_FLOWS), GFP_KERNEL);
	if (!msg)
		goto done;
	hash_for_each(apps, bucket, app, node) {
		spin_lock_bh(&flow_lock);
		if (!app->report->cnt) {
			spin_unlock_bh(&flow_lock);
			continue;
		}
		len = struct_size(msg, afi, app->report->cnt);
		memcpy(msg, app->report, len);
		app->report->cnt = 0;
		spin_unlock_bh(&flow_lock);
		minet_nl_notify(msg, len);
	}
	kfree(msg);
done:
	mutex_unlock(&app_mutex);
	schedule_delayed_work(&monitor, 5 * HZ);
}

static bool __flow_equal(flow_id *id1, flow_id *id2)
{
	if (id1->family != id2->family)
		return false;
	if (id1->protocol != id2->protocol)
		return false;
	if (id1->dest_port != id2->dest_port)
		return false;
	if (id1->family == PF_INET)
		return (id1->dest_addr.ip4_addr == id2->dest_addr.ip4_addr);
	else
		return ipv6_addr_equal(&id1->dest_addr.ip6_addr, &id2->dest_addr.ip6_addr);
}

static bool is_local_or_lan_addr(__be32 ip_addr)
{
	return ipv4_is_loopback(ip_addr) ||
		ipv4_is_multicast(ip_addr) ||
		ipv4_is_local_multicast(ip_addr) ||
		ipv4_is_lbcast(ip_addr) ||
		ipv4_is_private_10(ip_addr) ||
		ipv4_is_private_172(ip_addr) ||
		ipv4_is_private_192(ip_addr) ||
		ipv4_is_linklocal_169(ip_addr);
}

/* Preserve the vendor conntrack UID fallback for reply packets without a
 * full socket. Use the same OEM slot as Xiaomi's mi_net implementation.
 */
static bool packet_uid(struct sk_buff *skb, bool in, u32 *uid)
{
	struct sock *sk = skb_to_full_sk(skb);
	enum ip_conntrack_info ctinfo;
	struct nf_conn *ct = nf_ct_get(skb, &ctinfo);

	if (sk && sk_fullsock(sk) &&
	    (sk->sk_type == SOCK_STREAM || sk->sk_type == SOCK_DGRAM)) {
		*uid = __kuid_val(sk->sk_uid);
		if (!in && ct && ctinfo == IP_CT_NEW)
			WRITE_ONCE(ct->android_oem_data1, *uid);
		return *uid != U32_MAX;
	}
	if (!ct || (ctinfo != IP_CT_ESTABLISHED_REPLY && ctinfo != IP_CT_ESTABLISHED))
		return false;
	*uid = READ_ONCE(ct->android_oem_data1);
	return *uid != U32_MAX;
}

static bool flow_key(struct sk_buff *skb, u16 family, bool in, flow_id *id)
{
	struct { __be16 source, dest; } pair, *ports;
	int offset = skb_network_offset(skb);

	if (offset < 0)
		return false;
	id->family = family;
	if (family == PF_INET) {
		struct iphdr buf;
		const struct iphdr *ip = skb_header_pointer(skb, offset, sizeof(buf), &buf);

		if (!ip || ip->version != 4 || ip->ihl < 5 || (ip->frag_off & htons(IP_OFFSET)))
			return false;
		id->protocol = ip->protocol;
		id->dest_addr.ip4_addr = in ? ip->saddr : ip->daddr;
		id->src_addr.ip4_addr = in ? ip->daddr : ip->saddr;
		offset += 4 * ip->ihl;
	} else {
		struct ipv6hdr buf;
		const struct ipv6hdr *ip = skb_header_pointer(skb, offset, sizeof(buf), &buf);

		if (!ip || ip->version != 6)
			return false;
		id->protocol = ip->nexthdr;
		id->dest_addr.ip6_addr = in ? ip->saddr : ip->daddr;
		id->src_addr.ip6_addr = in ? ip->daddr : ip->saddr;
		offset += sizeof(*ip);
	}
	if (id->protocol != IPPROTO_TCP && id->protocol != IPPROTO_UDP)
		return false;
	ports = skb_header_pointer(skb, offset, sizeof(pair), &pair);
	if (!ports)
		return false;
	id->dest_port = ntohs(in ? ports->source : ports->dest);
	id->src_port = ntohs(in ? ports->dest : ports->source);
	return true;
}

static unsigned int minet_hook(void *priv, struct sk_buff *skb,
			       const struct nf_hook_state *state)
{
	bool in = state->hook == NF_INET_LOCAL_IN;
	struct minet_app *app;
	notify_flow *report;
	flow_id id;
	flow_stat *stat;
	u32 uid, i;

	memset(&id, 0, sizeof(id));
	if (!flow_key(skb, state->pf, in, &id) || !packet_uid(skb, in, &uid))
		return NF_ACCEPT;
	if (id.family == PF_INET && is_local_or_lan_addr(id.dest_addr.ip4_addr))
		return NF_ACCEPT;
	if (in)
		tl_after_filter_in(skb, uid);
	if (!READ_ONCE(app_count))
		return NF_ACCEPT;

	spin_lock_bh(&flow_lock);
	app = find_app(uid);
	if (!app)
		goto out;
	report = app->report;
	for (i = 0; i < report->cnt; i++)
		if (__flow_equal(&report->afi[i].id, &id))
			break;
	if (i == MAX_FLOWS)
		goto out;
	if (i == report->cnt) {
		report->afi[i].id = id;
		memset(&report->afi[i].stat, 0, sizeof(flow_stat));
		report->cnt++;
	}
	stat = &report->afi[i].stat;
	if (in) {
		stat->in_pkt++;
		stat->in_len += skb->len;
	} else {
		stat->out_pkt++;
		stat->out_len += skb->len;
	}
out:
	spin_unlock_bh(&flow_lock);
	return NF_ACCEPT;
}

static struct nf_hook_ops minet_hooks[] = {
	{
		.hook = minet_hook,
		.pf = PF_INET,
		.hooknum = NF_INET_LOCAL_IN,
		.priority = NF_IP_PRI_FILTER + 1,
	},
	{
		.hook = minet_hook,
		.pf = PF_INET,
		.hooknum = NF_INET_LOCAL_OUT,
		.priority = NF_IP_PRI_FILTER - 1,
	},
	{
		.hook = minet_hook,
		.pf = PF_INET6,
		.hooknum = NF_INET_LOCAL_IN,
		.priority = NF_IP_PRI_FILTER + 1,
	},
	{
		.hook = minet_hook,
		.pf = PF_INET6,
		.hooknum = NF_INET_LOCAL_OUT,
		.priority = NF_IP_PRI_FILTER - 1,
	},
};

static int __init minet_init_module(void)
{
	int ret;

	ret = minet_tc_limiter_init();
	if (ret)
		return ret;
	ret = nf_register_net_hooks(&init_net, minet_hooks, ARRAY_SIZE(minet_hooks));
	if (ret)
		goto stop_tc;
	ret = minet_nl_init();
	if (ret)
		goto stop_hooks;
	schedule_delayed_work(&monitor, 5 * HZ);
	return 0;

stop_hooks:
	nf_unregister_net_hooks(&init_net, minet_hooks, ARRAY_SIZE(minet_hooks));
	synchronize_net();
stop_tc:
	minet_tc_limiter_finit();
	return ret;
}

static void __exit minet_cleanup_module(void)
{
	minet_nl_quiesce();
	nf_unregister_net_hooks(&init_net, minet_hooks, ARRAY_SIZE(minet_hooks));
	synchronize_net();
	cancel_delayed_work_sync(&monitor);
	clear_app();
	minet_tc_limiter_finit();
	minet_nl_finit();
}

static int minet_uid = 1;
module_param(minet_uid, int, 00400);
MODULE_PARM_DESC(minet_uid, "app uid for minet to monitor");

module_init(minet_init_module);
module_exit(minet_cleanup_module);
MODULE_LICENSE("GPL v2");
MODULE_AUTHOR("Pengtao He <hepengtao@xiaomi.com>");
MODULE_DESCRIPTION("driver for minet");
MODULE_ALIAS_RTNL_LINK(DRV_NAME);
MODULE_VERSION(DRV_VERSION);
