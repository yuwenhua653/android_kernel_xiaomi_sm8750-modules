// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) Xiaomi Technologies Co., Ltd. 2019. All rights reserved.
 * Smart frozen control, adapted from MiCode dijun-v-oss for annibale.
 */

#define pr_fmt(fmt) "millet: " fmt
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/netlink.h>
#include <linux/skbuff.h>
#include <net/netlink.h>
#include "millet.h"

static_assert(sizeof(struct millet_userconf) == 80);
static_assert(offsetof(struct millet_userconf, mod) == 72);
static_assert(sizeof(struct millet_data) == 144);
static_assert(offsetof(struct millet_data, mod) == 104);

int frozen_uid_min = UID_MIN_VALUE;
EXPORT_SYMBOL_GPL(frozen_uid_min);
unsigned long binder_warn_ahead_space = WARN_AHEAD_SPACE;
EXPORT_SYMBOL_GPL(binder_warn_ahead_space);
unsigned int millet_debug;
EXPORT_SYMBOL_GPL(millet_debug);
bool millet_binder_switch = true;
EXPORT_SYMBOL_GPL(millet_binder_switch);
static int millet_freeze_switch;
module_param(millet_debug, uint, 0644);
module_param(frozen_uid_min, int, 0644);
module_param(binder_warn_ahead_space, ulong, 0644);
module_param(millet_freeze_switch, int, 0660);
module_param(millet_binder_switch, bool, 0644);

static struct millet_sock millet_sk;
static struct proc_dir_entry *millet_rootdir;
/* Receive hooks may sleep. Send hooks run from Binder, signal and softirq. */
static DEFINE_MUTEX(control_lock);
static const char * const names[MILLET_TYPES_NUM] = {
	"NULL", "SIG", "BINDER", "BINDER_STAT", "MEM", "PKG", "HANDSHK",
};

/* The legacy wire record has pointer slots and implicit padding. Never copy
 * either from a producer, even for an authorised listener.
 */
static void fill_event(struct millet_data *out, const struct millet_data *in,
		       int monitor)
{
	struct timespec64 now;

	memset(out, 0, sizeof(*out));
	out->owner = in->owner;
	out->monitor = monitor;
	out->msg_type = in->msg_type;
	out->src_port = MILLET_KERNEL_ID;
	out->dst_port = MILLET_USER_ID;
	ktime_get_ts64(&now);
	out->tm.sec = now.tv_sec;
	out->tm.nsec = now.tv_nsec;
	if (in->msg_type == LOOPBACK_MSG)
		return;

	out->uid = in->uid;
	switch (in->owner) {
	case SIG_TYPE:
		out->pri[0] = in->pri[0];
		out->mod.k_priv.sig.killed_pid = in->mod.k_priv.sig.killed_pid;
		out->mod.k_priv.sig.reason = in->mod.k_priv.sig.reason;
		break;
	case BINDER_TYPE: {
		struct trans_s *dst = &out->mod.k_priv.binder.trans;
		const struct trans_s *src = &in->mod.k_priv.binder.trans;

		out->pri[0] = in->pri[0];
		dst->caller_uid = src->caller_uid;
		dst->caller_pid = src->caller_pid;
		dst->caller_tid = src->caller_tid;
		dst->dst_pid = src->dst_pid;
		dst->tf_oneway = src->tf_oneway;
		dst->code = src->code;
		break;
	}
	case BINDER_ST_TYPE:
		out->mod.k_priv.binder.stat.pid = in->mod.k_priv.binder.stat.pid;
		out->mod.k_priv.binder.stat.tid = in->mod.k_priv.binder.stat.tid;
		out->mod.k_priv.binder.stat.reason = in->mod.k_priv.binder.stat.reason;
		break;
	case PKG_TYPE:
		out->mod.k_priv.pkg.pkg_owner = in->mod.k_priv.pkg.pkg_owner;
		out->mod.k_priv.pkg.owner_pid = in->mod.k_priv.pkg.owner_pid;
		break;
	default:
		break;
	}
}

int millet_sendto_user(struct task_struct *tsk, struct millet_data *data,
		       struct millet_sock *sk)
{
	struct sk_buff *skb;
	struct nlmsghdr *nlh;
	int monitor;
	u32 port;

	if (sk != &millet_sk || !data || !TYPE_VALID(data->owner) ||
	    (data->msg_type != MSG_TO_USER && data->msg_type != LOOPBACK_MSG))
		return -EINVAL;
	monitor = READ_ONCE(sk->mod[data->owner].monitor);
	if (!TYPE_VALID(monitor) || !atomic_read(&sk->mod[monitor].has_init))
		return -ENODEV;
	port = atomic_read(&sk->mod[monitor].port);
	if (!port)
		return -ENOTCONN;

	skb = nlmsg_new(sizeof(*data), GFP_ATOMIC);
	if (!skb)
		return -ENOMEM;
	nlh = nlmsg_put(skb, 0, 0, 0, sizeof(*data), 0);
	if (!nlh) {
		kfree_skb(skb);
		return -EMSGSIZE;
	}
	fill_event(nlmsg_data(nlh), data, monitor);
	return nlmsg_unicast(sk->sock, skb, port);
}
EXPORT_SYMBOL_GPL(millet_sendto_user);

int millet_sendmsg(enum MILLET_TYPE type, struct task_struct *tsk,
		   struct millet_data *data)
{
	struct mod_info *mod;
	send_hook send;
	unsigned long flags;
	ktime_t start;
	int ret = -ENODEV;

	if (!TYPE_VALID(type) || !data)
		return -EINVAL;
	mod = &millet_sk.mod[type];
	rcu_read_lock();
	if (!atomic_read_acquire(&mod->has_init))
		goto out;
	send = READ_ONCE(mod->send_to);
	if (!send)
		goto out;
	start = ktime_get();
	ret = send(tsk, data, &millet_sk);
	spin_lock_irqsave(&mod->lock, flags);
	if (ret < 0)
		mod->stat.send_fail++;
	else
		mod->stat.send_suc++;
	mod->stat.runtime += ktime_us_delta(ktime_get(), start);
	spin_unlock_irqrestore(&mod->lock, flags);
out:
	rcu_read_unlock();
	return ret;
}
EXPORT_SYMBOL_GPL(millet_sendmsg);

static void recv_handler(struct sk_buff *skb)
{
	struct millet_userconf conf;
	struct nlmsghdr *nlh;
	struct mod_info *mod;
	uid_t uid = __kuid_val(NETLINK_CREDS(skb)->uid);
	u32 from = NETLINK_CB(skb).portid;

	if ((uid != 0 && uid != 1000) || !from ||
	    skb->len != nlmsg_total_size(sizeof(conf)) ||
	    !pskb_may_pull(skb, skb->len))
		return;
	nlh = nlmsg_hdr(skb);
	if (!nlmsg_ok(nlh, skb->len) || nlmsg_len(nlh) != sizeof(conf))
		return;
	memcpy(&conf, nlmsg_data(nlh), sizeof(conf));
	if (conf.src_port != MILLET_USER_ID || conf.dst_port != MILLET_KERNEL_ID ||
	    !TYPE_VALID(conf.owner))
		return;

	mutex_lock(&control_lock);
	mod = &millet_sk.mod[conf.owner];
	if (!atomic_read(&mod->has_init))
		goto out;
	if (unlikely(READ_ONCE(millet_debug)))
		pr_info_ratelimited("owner=%u command=%u port=%u\n",
				    conf.owner, conf.msg_type, from);
	if (conf.msg_type == LOOPBACK_MSG) {
		struct millet_data reply = {
			.owner = conf.owner,
			.msg_type = LOOPBACK_MSG,
		};

		atomic_set(&mod->port, from);
		atomic_set(&mod->loop_init, 1);
		millet_sendto_user(current, &reply, &millet_sk);
	} else if (conf.msg_type == MSG_TO_KERN && mod->recv_from) {
		mod->recv_from(&conf, sizeof(conf));
	}
out:
	mutex_unlock(&control_lock);
}

/* Invalidate bindings when the corresponding listener closes. */
static int millet_release(struct notifier_block *nb, unsigned long event, void *ptr)
{
	struct netlink_notify *n = ptr;
	int i;

	if (event != NETLINK_URELEASE || n->protocol != NETLINK_MILLET ||
	    n->net != &init_net)
		return NOTIFY_DONE;
	mutex_lock(&control_lock);
	for (i = 1; i < MILLET_TYPES_NUM; i++) {
		struct mod_info *mod = &millet_sk.mod[i];

		if (atomic_read(&mod->port) == n->portid) {
			if (i == BINDER_TYPE || i == PKG_TYPE)
				WRITE_ONCE(freezebinder_enable, 0);
			atomic_set(&mod->port, 0);
			atomic_set(&mod->loop_init, 0);
		}
	}
	mutex_unlock(&control_lock);
	return NOTIFY_OK;
}

static struct notifier_block close_nb = {
	.notifier_call = millet_release,
};

int register_millet_hook(int type, recv_hook recv_from, send_hook send_to,
			 init_hook init)
{
	struct mod_info *mod;
	int ret = 0;

	if (!TYPE_VALID(type) || !init || !send_to)
		return -EINVAL;
	mod = &millet_sk.mod[type];
	mutex_lock(&control_lock);
	if (mod->init) {
		ret = -EBUSY;
	} else {
		mod->init = init;
		mod->recv_from = recv_from;
		WRITE_ONCE(mod->send_to, send_to);
	}
	mutex_unlock(&control_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(register_millet_hook);

int init_millet_subsystem(int type)
{
	struct mod_info *mod;
	int ret = 0;

	if (!TYPE_VALID(type))
		return -EINVAL;
	mod = &millet_sk.mod[type];
	mutex_lock(&control_lock);
	if (!mod->init)
		ret = -ENODEV;
	else if (atomic_read(&mod->has_init))
		ret = -EALREADY;
	else {
		mod->init(&millet_sk);
		atomic_set_release(&mod->has_init, 1);
	}
	mutex_unlock(&control_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(init_millet_subsystem);

int unregister_millet_hook(int type)
{
	struct mod_info *mod;

	if (!TYPE_VALID(type))
		return -EINVAL;
	mod = &millet_sk.mod[type];
	mutex_lock(&control_lock);
	if (type == BINDER_TYPE || type == PKG_TYPE)
		WRITE_ONCE(freezebinder_enable, 0);
	atomic_set(&mod->has_init, 0);
	WRITE_ONCE(mod->send_to, NULL);
	synchronize_rcu();
	atomic_set(&mod->port, 0);
	atomic_set(&mod->loop_init, 0);
	mod->recv_from = NULL;
	mod->init = NULL;
	mod->priv = NULL;
	mutex_unlock(&control_lock);
	return 0;
}
EXPORT_SYMBOL_GPL(unregister_millet_hook);

static void show_blacklist(struct seq_file *m, const char *name, atomic_t *rec)
{
	int i;

	seq_printf(m, "\n%s:\n", name);
	for (i = 0; i < BLACK_SLOTS; i++) {
		int val = atomic_read(&rec[i]);

		if (val)
			seq_printf(m, "%d,", val);
	}
}

static int millet_stat_show(struct seq_file *m, void *unused)
{
	u64 success = 0, fail = 0, runtime = 0;
	unsigned long flags;
	int i;

	for (i = 1; i < MILLET_TYPES_NUM; i++) {
		struct mod_info *mod = &millet_sk.mod[i];
		typeof(mod->stat) stat;

		spin_lock_irqsave(&mod->lock, flags);
		stat = mod->stat;
		spin_unlock_irqrestore(&mod->lock, flags);
		if (!stat.send_suc && !stat.send_fail)
			continue;
		success += stat.send_suc;
		fail += stat.send_fail;
		runtime += stat.runtime;
		seq_printf(m, "name: %s mod id %d:\n", mod->name, i);
		seq_printf(m, "send suc: %llu\nsend fail: %llu\nruntime: %llu us\n\n",
			   stat.send_suc, stat.send_fail, stat.runtime);
	}
	seq_puts(m, "---------total info--------------------\n");
	seq_printf(m, "send_suc: %llu\nsend_fail: %llu\nruntime: %llu us\n",
		   success, fail, runtime);
	seq_puts(m, "core_uid_rec:\n");
	core_uid_hash_show(m, ",");
	seq_puts(m, "\nuid_rec:\n");
	uid_rec_hash_show(m, "\t");
	show_blacklist(m, "core_black_pid_rec", core_black_pid_rec);
	show_blacklist(m, "core_black_uid_rec", core_black_uid_rec);
	seq_putc(m, '\n');
	return 0;
}

static int millet_stat_open(struct inode *inode, struct file *file)
{
	return single_open(file, millet_stat_show, NULL);
}

static ssize_t millet_stat_write(struct file *file, const char __user *buf,
				 size_t count, loff_t *pos)
{
	unsigned long flags;
	int i, value, ret;

	if (!count || count > 16)
		return -EINVAL;
	ret = kstrtoint_from_user(buf, count, 10, &value);
	if (ret)
		return ret;
	if (value != 1)
		return -EINVAL;
	for (i = 1; i < MILLET_TYPES_NUM; i++) {
		struct mod_info *mod = &millet_sk.mod[i];

		spin_lock_irqsave(&mod->lock, flags);
		memset(&mod->stat, 0, sizeof(mod->stat));
		spin_unlock_irqrestore(&mod->lock, flags);
	}
	return count;
}

static const struct proc_ops stat_ops = {
	.proc_open = millet_stat_open,
	.proc_read = seq_read,
	.proc_write = millet_stat_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static int millet_version_show(struct seq_file *m, void *unused)
{
	seq_printf(m, "%d\n", VERSION_1_0);
	return 0;
}

static int __init millet_init(void)
{
	struct netlink_kernel_cfg cfg = { .input = recv_handler };
	int i, ret;

	for (i = 0; i < MILLET_TYPES_NUM; i++) {
		struct mod_info *mod = &millet_sk.mod[i];

		spin_lock_init(&mod->lock);
		strscpy(mod->name, names[i], sizeof(mod->name));
	}
	ret = netlink_register_notifier(&close_nb);
	if (ret)
		return ret;
	millet_sk.sock = netlink_kernel_create(&init_net, NETLINK_MILLET, &cfg);
	if (!millet_sk.sock) {
		ret = -EADDRINUSE;
		goto err_nb;
	}
	millet_rootdir = proc_mkdir("millet", NULL);
	if (!millet_rootdir ||
	    !proc_create("millet_stat", 0644, millet_rootdir, &stat_ops) ||
	    !proc_create_single("version", 0444, millet_rootdir, millet_version_show)) {
		proc_remove(millet_rootdir);
		netlink_kernel_release(millet_sk.sock);
		ret = -ENOMEM;
		goto err_nb;
	}
	return 0;

err_nb:
	netlink_unregister_notifier(&close_nb);
	return ret;
}

static void __exit millet_exit(void)
{
	proc_remove(millet_rootdir);
	netlink_kernel_release(millet_sk.sock);
	netlink_unregister_notifier(&close_nb);
	uid_rec_hash_clear();
	core_uid_hash_clear();
}

module_init(millet_init);
module_exit(millet_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet smart frozen control subsystem");
