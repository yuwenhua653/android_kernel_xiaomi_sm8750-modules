/* SPDX-License-Identifier: GPL-2.0-only */
/* Adapted from Xiaomi MiCode dijun-v-oss, Power_ProcessFreeze. */
#ifndef BINDER_OEM_H
#define BINDER_OEM_H
#include "millet.h"

struct binder_proc;
typedef void (*type_binder_send_hook)(struct task_struct *dst, struct task_struct *src,
				      int caller_tid, bool oneway, int code);
typedef void (*type_binder_trans_hook)(struct task_struct *dst, struct task_struct *src,
				       int caller_tid, bool oneway, int code,
				       struct binder_proc *proc);
typedef void (*type_binder_query_hook)(int uid, struct task_struct *tsk, int tid, int pid,
				       enum BINDER_STAT reason);

struct oem_binder_hook {
	unsigned long oem_wahead_thresh;
	unsigned long oem_wahead_space;

	type_binder_send_hook oem_buf_overflow_hook;
	type_binder_send_hook oem_reply_hook;
	type_binder_trans_hook oem_trans_hook;
	type_binder_send_hook oem_wait4_hook;
	type_binder_query_hook oem_query_st_hook;
};

void oem_register_binder_hook(struct oem_binder_hook *set);
int reset_isfrozen(int uid, int pid, int found, struct binder_proc *proc);
void query_binder_app_stat(int uid);
#endif
