/* SPDX-License-Identifier: GPL-2.0-only */
/* Copyright (C) 2021 Xiaomi Inc. */
#ifndef ANNIBALE_PERFMGR_H
#define ANNIBALE_PERFMGR_H

#include <linux/devfreq.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/workqueue.h>

/* Keep the 40-byte arm64 and compat layout, including the alignment hole. */
struct _BUFFER_PACKAGE {
	__u32 pid;
	union {
		__u32 start;
		__u32 connectedAPI;
	};
	union {
		__aligned_u64 frame_time;
		__aligned_u64 bufID;
	};
	__aligned_u64 frame_id;
	__s32 queue_SF;
	__aligned_u64 identifier;
};

#define BUFFER_QUEUE		_IOW('g', 1, struct _BUFFER_PACKAGE)
#define BUFFER_QUEUE_CONNECT	_IOW('g', 15, struct _BUFFER_PACKAGE)
#define BUFFER_GPU_HINT		_IOW('g', 16, struct _BUFFER_PACKAGE)

struct perf_setting {
	int *value;
	int lower;
	int upper;
	void (*changed)(int value);
};

extern struct mutex perf_lock;
extern const struct kernel_param_ops perf_param_ops;
extern bool perf_online;

#define PERF_CONTROL(key, initial, lo, hi, cb)				\
	static int key = (initial);					\
	static struct perf_setting param_##key = { &key, lo, hi, cb };	\
	module_param_cb(key, &perf_param_ops, &param_##key, 0644);	\
	__MODULE_PARM_TYPE(key, "int")

#define PERF_INT(key, initial, lo, hi) PERF_CONTROL(key, initial, lo, hi, NULL)
#define PERF_BOOL(key, initial) PERF_INT(key, initial, 0, 1)

int perf_votes_start(void);
void perf_votes_stop(void);
void perf_ddr_vote(unsigned int cpu_khz);
void perf_ddr_release(void);
void perf_gpu_stop(void);
void perf_gpu_reset(void);
int perf_gpu_event(const struct _BUFFER_PACKAGE *msg, int fps);
int perf_gpu_show(struct seq_file *m, void *v);
void get_perfmgr_devfreq(struct devfreq *df);
int perfmgr_get_gpu_hook(unsigned long *freq, bool *check_return);
extern int (*perfmgr_notify_gpu_freq_fp)(bool need_update);
#endif
