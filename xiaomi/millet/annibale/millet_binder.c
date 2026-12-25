// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) Xiaomi Technologies Co., Ltd. 2020. All rights reserved.
 * Millet Binder notifications, adapted from MiCode dijun-v-oss.
 */
#include <linux/module.h>
#include "binder_oem.h"

#define FILTERED_EVENT_OFFSET	111

static void binder_event(enum BINDER_EXTRA_MSG event, struct task_struct *dst,
			 struct task_struct *src, int tid, bool oneway, int code,
			 struct binder_proc *target)
{
	struct millet_data data = {};
	struct trans_s *trans = &data.mod.k_priv.binder.trans;
	int allowed, state;

	if (!dst || !src || !frozen_task_group(dst))
		return;
	data.uid = __kuid_val(task_uid(dst));
	trans->caller_uid = __kuid_val(task_uid(src));
	trans->caller_pid = task_pid_nr(src);
	trans->caller_tid = tid;
	trans->dst_pid = task_pid_nr(dst);
	trans->tf_oneway = oneway;
	trans->code = code;

	if (event == BINDER_TRANS) {
		if (data.uid <= READ_ONCE(frozen_uid_min) || src == dst)
			return;
	} else if (event != BINDER_BUFF_WARN) {
		if (data.uid > READ_ONCE(frozen_uid_min) ||
		    (event == BINDER_THREAD_HAS_WORK && src == dst))
			return;
	}

	data.pri[0] = event;
	if (event != BINDER_BUFF_WARN && READ_ONCE(freezebinder_enable)) {
		allowed = find_and_clear_piduid(trans->caller_uid, src, data.uid);
		if (target && !oneway) {
			state = reset_isfrozen(trans->caller_uid, trans->dst_pid, allowed, target);
			if ((allowed && state == 1) || state == 2)
				data.pri[0] = BINDER_TRANS_NO_FREEZEBINDER;
		}
		if (!allowed && data.pri[0] != BINDER_TRANS_NO_FREEZEBINDER) {
			if (oneway)
				return;
			data.pri[0] += FILTERED_EVENT_OFFSET;
		}
	}
	millet_sendmsg(BINDER_TYPE, dst, &data);
}

static void mi_binder_reply_hook(struct task_struct *dst, struct task_struct *src,
				int tid, bool oneway, int code)
{
	binder_event(BINDER_REPLY, dst, src, tid, oneway, code, NULL);
}

static void mi_binder_trans_hook(struct task_struct *dst, struct task_struct *src,
				int tid, bool oneway, int code, struct binder_proc *target)
{
	binder_event(BINDER_TRANS, dst, src, tid, oneway, code, target);
}

static void mi_binder_wait4_hook(struct task_struct *dst, struct task_struct *src,
				int tid, bool oneway, int code)
{
	binder_event(BINDER_THREAD_HAS_WORK, dst, src, tid, oneway, code, NULL);
}

static void mi_binder_overflow_hook(struct task_struct *dst, struct task_struct *src,
				   int tid, bool oneway, int code)
{
	binder_event(BINDER_BUFF_WARN, dst, src, tid, oneway, code, NULL);
}

static void mi_query_binder_st_hook(int uid, struct task_struct *tsk, int tid, int pid,
				    enum BINDER_STAT reason)
{
	struct millet_data data = {};

	data.uid = uid;
	data.mod.k_priv.binder.stat.tid = tid;
	data.mod.k_priv.binder.stat.pid = pid;
	data.mod.k_priv.binder.stat.reason = reason;
	millet_sendmsg(BINDER_ST_TYPE, tsk, &data);
}

static int binder_sendmsg(struct task_struct *tsk, struct millet_data *data,
			  struct millet_sock *sk)
{
	data->msg_type = MSG_TO_USER;
	data->owner = BINDER_TYPE;
	return millet_sendto_user(tsk, data, sk);
}

static int binder_st_sendmsg(struct task_struct *tsk, struct millet_data *data,
			     struct millet_sock *sk)
{
	data->msg_type = MSG_TO_USER;
	data->owner = BINDER_ST_TYPE;
	return millet_sendto_user(tsk, data, sk);
}

static void binder_init_millet(struct millet_sock *sk)
{
	WRITE_ONCE(sk->mod[BINDER_TYPE].monitor, BINDER_TYPE);
}

static void binder_st_init_millet(struct millet_sock *sk)
{
	WRITE_ONCE(sk->mod[BINDER_ST_TYPE].monitor, BINDER_TYPE);
}

static void binder_recv_hook(void *data, unsigned int len)
{
	const struct millet_userconf *conf = data;

	if (len == sizeof(*conf))
		query_binder_app_stat(conf->mod.u_priv.binder_st.uid);
}

static int __init init_millet_binder_drv(void)
{
	struct oem_binder_hook set = {
		.oem_wahead_thresh = WARN_AHEAD_MSGS,
		.oem_wahead_space = WARN_AHEAD_SPACE,
		.oem_reply_hook = mi_binder_reply_hook,
		.oem_trans_hook = mi_binder_trans_hook,
		.oem_wait4_hook = mi_binder_wait4_hook,
		.oem_query_st_hook = mi_query_binder_st_hook,
		.oem_buf_overflow_hook = mi_binder_overflow_hook,
	};
	int ret;

	ret = millet_start(BINDER_TYPE, NULL, binder_sendmsg, binder_init_millet);
	if (ret)
		return ret;
	ret = millet_start(BINDER_ST_TYPE, binder_recv_hook, binder_st_sendmsg,
			   binder_st_init_millet);
	if (ret) {
		unregister_millet_hook(BINDER_TYPE);
		return ret;
	}
	oem_register_binder_hook(&set);
	return 0;
}

static void __exit exit_millet_binder_drv(void)
{
	oem_register_binder_hook(NULL);
	unregister_millet_hook(BINDER_ST_TYPE);
	unregister_millet_hook(BINDER_TYPE);
}

module_init(init_millet_binder_drv);
module_exit(exit_millet_binder_drv);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet frozen Binder events and status queries");
