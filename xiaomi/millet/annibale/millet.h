/* SPDX-License-Identifier: GPL-2.0-only */
// MIUI ADD: Power_ProcessFreeze
#ifndef MILLET_H
#define MILLET_H

#include <linux/freezer.h>
#include <net/sock.h>
#include <linux/proc_fs.h>
#include <linux/sched.h>
#include "uapi/millet.h"
#include <linux/cgroup.h>
#include <linux/seq_file.h>

#define WARN_AHEAD_MSGS		3
#define WARN_AHEAD_SPACE	(1 << 17)

struct millet_sock;
typedef void (*recv_hook)(void *data, unsigned int len);
typedef int (*send_hook)(struct task_struct *tsk,
		struct millet_data *data, struct millet_sock *sk);
typedef void (*init_hook)(struct millet_sock *sk);

struct millet_sock {
	struct sock *sock;

	struct mod_info {
		int id;
		enum MILLET_TYPE monitor;
		atomic_t port;
		atomic_t loop_init;
		recv_hook recv_from;
		send_hook send_to;
		init_hook init;
		spinlock_t lock;
		struct {
			u64 send_suc;
			u64 send_fail;
			u64 runtime;
		} stat;
		char name[NAME_MAXLEN];
		void *priv;
		atomic_t has_init;
	} mod[MILLET_TYPES_NUM];
};

static inline bool cgroup_task_freeze(struct task_struct *task)
{
	bool ret;

	if (task->flags & PF_KTHREAD)
		return false;
	rcu_read_lock();
	ret = test_bit(CGRP_FREEZE, &task_dfl_cgroup(task)->flags);
	rcu_read_unlock();
	return ret;
}

static inline bool frozen_task_group(struct task_struct *task)
{
	return freezing(task) || cgroup_task_freeze(task) || cgroup_task_frozen(task);
}

extern int frozen_uid_min;
extern unsigned int millet_debug;
extern unsigned long binder_warn_ahead_space;
extern bool millet_binder_switch;
extern int freezebinder_enable;

#define CORE_UID_SLOTS 74
#define BLACK_SLOTS 10
extern atomic_t core_uid_rec[CORE_UID_SLOTS];
extern atomic_t core_black_pid_rec[BLACK_SLOTS];
extern atomic_t core_black_uid_rec[BLACK_SLOTS];

int core_uid_hash_add(uid_t uid);
int core_uid_hash_del(uid_t uid);
int core_uid_hash_find(uid_t uid);
void core_uid_hash_clear(void);
void core_uid_hash_show(struct seq_file *m, char *sep);
int uid_rec_hash_add(uid_t uid);
int uid_rec_hash_del(uid_t uid);
int uid_rec_hash_find(uid_t uid);
int uid_rec_hash_find_and_clear(uid_t uid);
void uid_rec_hash_clear(void);
void uid_rec_hash_show(struct seq_file *m, char *sep);
void millet_sig(void *unused, int sig, struct task_struct *killer, struct task_struct *dst);
int find_and_clear_piduid(uid_t srcuid, struct task_struct *src, uid_t dstuid);

int millet_sendmsg(enum MILLET_TYPE type, struct task_struct *tsk,
		   struct millet_data *data);
int millet_sendto_user(struct task_struct *tsk, struct millet_data *data,
		       struct millet_sock *sk);
int register_millet_hook(int type, recv_hook recv_from, send_hook send_to,
			 init_hook init);
int unregister_millet_hook(int type);
int init_millet_subsystem(int type);

static inline int millet_start(int type, recv_hook recv_from, send_hook send_to,
			       init_hook init)
{
	int ret = register_millet_hook(type, recv_from, send_to, init);

	if (ret)
		return ret;
	ret = init_millet_subsystem(type);
	if (ret)
		unregister_millet_hook(type);
	return ret;
}

#endif
