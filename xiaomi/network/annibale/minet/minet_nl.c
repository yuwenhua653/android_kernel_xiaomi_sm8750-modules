// SPDX-License-Identifier: GPL-2.0-only
#include <net/netlink.h>
#include <net/genetlink.h>
#include <linux/version.h>
#include <linux/kernel.h>
#include <linux/types.h>
#include <linux/module.h>
#include <linux/socket.h>
#include <linux/rtnetlink.h>
#include <net/rtnetlink.h>

#include "minet_nl.h"
#include "minet_debug.h"
#include "minet_tc.h"

/* Stop userspace mutations before dismantling timers and packet hooks. */
static DEFINE_MUTEX(ctrl_lock);
static bool running;

static int minet_nl_command(struct sk_buff *skb, struct genl_info *info)
{
	struct nlattr *attr = info->attrs[MINET_ATTR_COMMON];
	void *data = attr ? nla_data(attr) : NULL;
	int len = attr ? nla_len(attr) : 0;
	int ret;

	mutex_lock(&ctrl_lock);
	if (!running) {
		ret = -ESHUTDOWN;
		goto out;
	}
	switch (info->genlhdr->cmd) {
	case MINET_CMD_SET:
		ret = minet_set_app(data, len);
		break;
	case MINET_CMD_TC_ENABLE_SET:
		ret = minet_set_tc_enable(data, len, info);
		break;
	case MINET_CMD_TC_LIST_SET:
		ret = minet_set_tc_list(data, len, info);
		break;
	case MINET_CMD_TC_LIST_DUMP:
		ret = minet_dump_tc_list(data, len, info);
		break;
	default:
		ret = -EOPNOTSUPP;
	}
out:
	mutex_unlock(&ctrl_lock);
	return ret;
}

static struct nla_policy minet_genl_policy[MINET_ATTR_MAX + 1] = {
	[MINET_ATTR_UNSPEC]	     	= { .type = NLA_UNSPEC, },
	[MINET_ATTR_COMMON]    		= { .type = NLA_UNSPEC },
};

static struct genl_ops minet_nl_ops[] = {
	{
		.cmd = MINET_CMD_SET,
		.validate = GENL_DONT_VALIDATE_STRICT | GENL_DONT_VALIDATE_DUMP,
		.doit = minet_nl_command,
		.flags = GENL_ADMIN_PERM,
	},
	{
		.cmd = MINET_CMD_TC_ENABLE_SET,
		.validate = GENL_DONT_VALIDATE_STRICT | GENL_DONT_VALIDATE_DUMP,
		.doit = minet_nl_command,
		.flags = GENL_ADMIN_PERM,
	},
	{
		.cmd = MINET_CMD_TC_LIST_SET,
		.validate = GENL_DONT_VALIDATE_STRICT | GENL_DONT_VALIDATE_DUMP,
		.doit = minet_nl_command,
		.flags = GENL_ADMIN_PERM,
	},
	{
		.cmd = MINET_CMD_TC_LIST_DUMP,
		.validate = GENL_DONT_VALIDATE_STRICT | GENL_DONT_VALIDATE_DUMP,
		.doit = minet_nl_command,
		.flags = GENL_ADMIN_PERM,
	},
};

static struct genl_multicast_group minet_nl_mcgrps[] = {
		{ .name = MINET_GENERIC_EVENT_MCGRP_NAME, .flags = GENL_ADMIN_PERM },
};

static struct genl_family minet_nl_family __ro_after_init = {
	.name       = MINET_GENERIC_NAME,
	.version    = MINET_GENERIC_VERSION,
	.maxattr    = MINET_ATTR_MAX,
	.policy     = minet_genl_policy,
	.module		= THIS_MODULE,
	.ops		= minet_nl_ops,
	.n_ops		= ARRAY_SIZE(minet_nl_ops),
	.mcgrps		= minet_nl_mcgrps,
	.n_mcgrps	= ARRAY_SIZE(minet_nl_mcgrps),
	#if (LINUX_VERSION_CODE > KERNEL_VERSION(6, 1, 0))
	.resv_start_op	= MINET_CMD_MAX + 1,
	#endif
};

int minet_nl_msg(void *data, int len, pid_t pid, u8 cmd, u8 attr)
{
	struct sk_buff *skb;
	void *hdr;

	skb = genlmsg_new(nla_total_size(len), GFP_ATOMIC);
	if (!skb)
		return -ENOMEM;

	hdr = genlmsg_put(skb, pid, 0, &minet_nl_family, 0, cmd);
	if (!hdr)
		goto out_free;

	if (nla_put(skb, attr, len, data))
		goto out_cancel;

	genlmsg_end(skb, hdr);

	if (pid) {
		return genlmsg_unicast(&init_net, skb, pid);
	} else {
		return genlmsg_multicast(&minet_nl_family, skb, 0, 0, GFP_ATOMIC);
	}

out_cancel:
	genlmsg_cancel(skb, hdr);
out_free:
	nlmsg_free(skb);
	return -EMSGSIZE;
}

static inline int __minet_nl_notify(void *data, int len, u8 attr)
{
	return minet_nl_msg(data, len, 0, MINET_CMD_NOTIFY, attr);
}

int minet_nl_notify(void *data, int len)
{
	minet_dbg("%s %d", __func__, len);
	return __minet_nl_notify(data, len, MINET_ATTR_COMMON);
}

int minet_idletimer_notify(void *data, int len)
{
	return minet_nl_msg(data, len, 0, MINET_CMD_IDLETIMER_NOTIFY, MINET_ATTR_COMMON);
}

int minet_nl_reply(void *data, int len, struct genl_info *info, u8 cmd, u8 attr)
{
	struct sk_buff *skb;
	void *hdr;

	skb = genlmsg_new(nla_total_size(len), GFP_KERNEL);
	if (!skb)
		return -ENOMEM;

	hdr = genlmsg_put(skb, info->snd_portid, info->snd_seq, &minet_nl_family, 0, cmd);
	if (!hdr)
		goto out_free;

	if (data && len > 0) {
		if (nla_put(skb, attr, len, data))
			goto out_cancel;
	}

	genlmsg_end(skb, hdr);
	return genlmsg_reply(skb, info);

out_cancel:
	genlmsg_cancel(skb, hdr);
out_free:
	nlmsg_free(skb);
	return -EMSGSIZE;
}

int __init minet_nl_init(void)
{
	int ret = genl_register_family(&minet_nl_family);

	if (!ret) {
		mutex_lock(&ctrl_lock);
		running = true;
		mutex_unlock(&ctrl_lock);
	}
	return ret;
}

void minet_nl_quiesce(void)
{
	mutex_lock(&ctrl_lock);
	running = false;
	mutex_unlock(&ctrl_lock);
}

void minet_nl_finit(void)
{
	genl_unregister_family(&minet_nl_family);
}
