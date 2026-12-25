// SPDX-License-Identifier: GPL-2.0-only
/* Adapted from Xiaomi MiCode dijun-v-oss, Power_ProcessFreeze. */
#include <linux/module.h>
#include <linux/netfilter.h>
#include <linux/netfilter_ipv4.h>
#include <linux/netfilter_ipv6.h>
#include <net/ip.h>
#include <net/ipv6.h>
#include <net/tcp.h>
#include "millet.h"

#define FREEZEBINDER_UID	111
#define USER_RANGE		100000

/* The control path is serialized by the core. Binder readers never sleep. */
static void update_blacklist(atomic_t *array, int val, bool add)
{
	int free = -1, i;

	for (i = 0; i < BLACK_SLOTS; i++) {
		int entry = atomic_read(&array[i]);

		if (entry == val) {
			if (!add)
				atomic_set(&array[i], 0);
			return;
		}
		if (!entry && free < 0)
			free = i;
	}
	if (add && free >= 0)
		atomic_set(&array[free], val);
}

static bool blacklisted(atomic_t *array, int val)
{
	int i;

	if (val > 0)
		for (i = 0; i < BLACK_SLOTS; i++)
			if (atomic_read(&array[i]) == val)
				return true;
	return false;
}

int find_and_clear_piduid(uid_t srcuid, struct task_struct *src, uid_t dstuid)
{
	uid_t appid = srcuid % USER_RANGE;

	if (!srcuid || !READ_ONCE(freezebinder_enable) || core_uid_hash_find(dstuid))
		return 1;
	if (!src || blacklisted(core_black_pid_rec, task_pid_nr(src)))
		return 0;
	if (appid >= READ_ONCE(frozen_uid_min))
		return core_uid_hash_find(srcuid);
	return !blacklisted(core_black_uid_rec, appid);
}
EXPORT_SYMBOL_GPL(find_and_clear_piduid);

static int pkg_sendmsg(struct task_struct *tsk, struct millet_data *data,
		       struct millet_sock *sk)
{
	data->msg_type = MSG_TO_USER;
	data->owner = PKG_TYPE;
	data->uid = data->mod.k_priv.pkg.pkg_owner;
	return millet_sendto_user(tsk, data, sk);
}

static int report_uid(uid_t uid)
{
	struct millet_data data = {};

	data.mod.k_priv.pkg.pkg_owner = uid;
	return millet_sendmsg(PKG_TYPE, current, &data);
}

static void pkg_recv_hook(void *payload, unsigned int len)
{
	const struct millet_userconf *conf = payload;
	const struct pkg_user *cmd;
	int uid, ret = 0;

	if (len != sizeof(*conf))
		return;
	cmd = &conf->mod.u_priv.pkg;
	uid = cmd->uid;
	if (cmd->cmd != CLEAR_ALL_UID && uid <= 0)
		return;
	switch (cmd->cmd) {
	case ADD_UID:
		ret = uid_rec_hash_add(uid);
		break;
	case DEL_UID:
		uid_rec_hash_del(uid);
		break;
	case CLEAR_ALL_UID:
		uid_rec_hash_clear();
		break;
	case ADD_CORE_UID:
		if (uid == FREEZEBINDER_UID) {
			if (!report_uid(uid))
				WRITE_ONCE(freezebinder_enable, 1);
		} else {
			ret = core_uid_hash_add(uid);
		}
		break;
	case DEL_CORE_UID:
		if (uid == FREEZEBINDER_UID)
			WRITE_ONCE(freezebinder_enable, 0);
		else
			core_uid_hash_del(uid);
		break;
	case ADD_CORE_BLACK_PID:
	case DEL_CORE_BLACK_PID:
		update_blacklist(core_black_pid_rec, uid, cmd->cmd == ADD_CORE_BLACK_PID);
		break;
	case ADD_CORE_BLACK_UID:
	case DEL_CORE_BLACK_UID:
		update_blacklist(core_black_uid_rec, uid, cmd->cmd == ADD_CORE_BLACK_UID);
		break;
	default:
		return;
	}
	if (ret)
		pr_warn_ratelimited("millet_pkg: UID registration failed (%d)\n", ret);
}

static void pkg_init_millet(struct millet_sock *sk)
{
	WRITE_ONCE(sk->mod[PKG_TYPE].monitor, PKG_TYPE);
}

static unsigned int pkg_in(void *priv, struct sk_buff *skb,
			   const struct nf_hook_state *state)
{
	struct sock *sk;
	uid_t uid;

	if (state->pf == NFPROTO_IPV4) {
		if (ip_hdr(skb)->protocol != IPPROTO_TCP)
			return NF_ACCEPT;
	} else {
		unsigned int offset = 0;

		if (ipv6_find_hdr(skb, &offset, -1, NULL, NULL) != IPPROTO_TCP)
			return NF_ACCEPT;
	}

	sk = skb_to_full_sk(skb);
	if (!sk || !sk_fullsock(sk))
		return NF_ACCEPT;
	uid = __kuid_val(sock_i_uid(sk));
	if (uid >= UID_MIN_VALUE && uid_rec_hash_find_and_clear(uid))
		report_uid(uid);
	return NF_ACCEPT;
}

static const struct nf_hook_ops pkg_nf_ops[] = {
	{
		.hook = pkg_in,
		.pf = NFPROTO_IPV4,
		.hooknum = NF_INET_LOCAL_IN,
		.priority = NF_IP_PRI_SELINUX_LAST + 1,
	}, {
		.hook = pkg_in,
		.pf = NFPROTO_IPV6,
		.hooknum = NF_INET_LOCAL_IN,
		.priority = NF_IP6_PRI_SELINUX_LAST + 1,
	},
};

static int __init millet_pkg_init(void)
{
	int ret;

	ret = nf_register_net_hooks(&init_net, pkg_nf_ops, ARRAY_SIZE(pkg_nf_ops));
	if (ret) {
		synchronize_net();
		return ret;
	}
	ret = millet_start(PKG_TYPE, pkg_recv_hook, pkg_sendmsg, pkg_init_millet);
	if (ret) {
		nf_unregister_net_hooks(&init_net, pkg_nf_ops, ARRAY_SIZE(pkg_nf_ops));
		synchronize_net();
	}
	return ret;
}

static void __exit millet_pkg_exit(void)
{
	int i;

	nf_unregister_net_hooks(&init_net, pkg_nf_ops, ARRAY_SIZE(pkg_nf_ops));
	synchronize_net();
	unregister_millet_hook(PKG_TYPE);
	WRITE_ONCE(freezebinder_enable, 0);
	uid_rec_hash_clear();
	core_uid_hash_clear();
	for (i = 0; i < BLACK_SLOTS; i++) {
		atomic_set(&core_black_pid_rec[i], 0);
		atomic_set(&core_black_uid_rec[i], 0);
	}
}

module_init(millet_pkg_init);
module_exit(millet_pkg_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet UID tracking for incoming TCP and Binder events");
