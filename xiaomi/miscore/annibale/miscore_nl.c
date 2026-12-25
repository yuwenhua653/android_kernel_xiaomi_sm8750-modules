// SPDX-License-Identifier: GPL-2.0-only
/* Annibale HyperOS network score control, derived from the Dada GPL port. */
#include <linux/notifier.h>
#include <net/net_namespace.h>
#include "miscore.h"

static struct genl_family miscore_nl_family;

int miscore_send(const struct miscore_report *report, u32 portid)
{
	struct sk_buff *skb;
	void *hdr;
	size_t len;

	if (!portid || !report->count || report->count > MISCORE_MAX_LINK)
		return -EINVAL;
	len = sizeof(report->count) + sizeof(report->links[0]) * report->count;
	skb = genlmsg_new(nla_total_size(len), GFP_ATOMIC);
	if (!skb)
		return -ENOMEM;
	hdr = genlmsg_put(skb, portid, 0, &miscore_nl_family, 0, MISCORE_NL_MSG_LINKINFO);
	if (!hdr || nla_put(skb, MISCORE_NL_ATTR_LINKINFO, len, report)) {
		nlmsg_free(skb);
		return -EMSGSIZE;
	}
	genlmsg_end(skb, hdr);
	return genlmsg_unicast(&init_net, skb, portid);
}

static int miscore_command(struct sk_buff *skb, struct genl_info *info)
{
	struct nlattr *attr = NULL;
	int i;

	if (!info->snd_portid)
		return -EINVAL;
	for (i = MISCORE_NL_ATTR_ENABLE; i <= MISCORE_NL_ATTR_PERIOD; i++) {
		if (!info->attrs[i])
			continue;
		if (attr)
			return -EINVAL;
		attr = info->attrs[i];
	}
	if (!attr)
		return -EINVAL;
	return miscore_update(nla_type(attr), nla_data(attr), nla_len(attr), info->snd_portid);
}

static const struct nla_policy miscore_policy[MISCORE_NL_ATTR_LINKINFO + 1] = {
	[MISCORE_NL_ATTR_ENABLE] = { .type = NLA_U32 },
	[MISCORE_NL_ATTR_APP] = { .type = NLA_BINARY, .len = sizeof(struct miscore_apps) },
	[MISCORE_NL_ATTR_LINK] = { .type = NLA_BINARY, .len = sizeof(struct miscore_link_cmd) },
	[MISCORE_NL_ATTR_PERIOD] = { .type = NLA_U32 },
	[MISCORE_NL_ATTR_LINKINFO] = { .type = NLA_REJECT },
};

static const struct genl_ops miscore_nl_ops[] = {
	{
		.cmd = MISCORE_NL_CMD,
		.doit = miscore_command,
		.flags = GENL_ADMIN_PERM,
	},
};

static struct genl_family miscore_nl_family = {
	.name = "nl_miscore",
	.version = 1,
	.maxattr = MISCORE_NL_ATTR_LINKINFO,
	.module = THIS_MODULE,
	.policy = miscore_policy,
	.ops = miscore_nl_ops,
	.n_ops = ARRAY_SIZE(miscore_nl_ops),
	.resv_start_op = 3,
};

static int on_release(struct notifier_block *nb, unsigned long event, void *data)
{
	struct netlink_notify *nl = data;

	if (event == NETLINK_URELEASE && nl->protocol == NETLINK_GENERIC &&
	    net_eq(nl->net, &init_net))
		miscore_client_closed(nl->portid);
	return NOTIFY_DONE;
}

static struct notifier_block client_notifier = {
	.notifier_call = on_release,
};

int miscore_nl_init(void)
{
	int ret;

	ret = netlink_register_notifier(&client_notifier);
	if (ret)
		return ret;
	ret = genl_register_family(&miscore_nl_family);
	if (ret)
		netlink_unregister_notifier(&client_notifier);
	return ret;
}

void miscore_nl_exit(void)
{
	genl_unregister_family(&miscore_nl_family);
	netlink_unregister_notifier(&client_notifier);
}
