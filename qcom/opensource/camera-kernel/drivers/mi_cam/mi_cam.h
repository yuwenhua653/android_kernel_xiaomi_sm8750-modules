/* SPDX-License-Identifier: GPL-2.0-only */
/* Copyright (c) 2017-2019, The Linux Foundation. All rights reserved. */
#ifndef MICAM_H
#define MICAM_H

#include <linux/ioctl.h>
#include <linux/percpu.h>
#include <linux/types.h>

#define MI_CAM_DEV_NAME "micam"
#define MI_CAM_SCHED "mi_cam_sched"
#define MI_CAM_SCHED_ENABLE   _IO(240, 0)
#define MI_CAM_SCHED_DISABLE  _IO(240, 1)
#define MI_CAM_SCHED_WRITE    _IOW(240, 2, unsigned int)
#define MI_CAM_SCHED_READ     _IOR(240, 3, unsigned int)
#define MI_CAM_SCHED_SET_WDOG _IO(240, 4)

#define CAM_CPUBG_DEFAULT_TL_THRESH 1024
#define CAM_CPUBG_DEFAULT_MAX_FREQ 2438400
#define MICAM_WATCHDOG_MS 5000

/* Exported per-CPU symbol layout shared with the vendor camera stack. */
struct micam_amu_data {
	int cpu;
	u64 mem_stall;
	u64 mem_stall_delta;
	u64 amu_cyc;
	u64 amu_cyc_delta;
	u64 last_update;
};
DECLARE_PER_CPU(struct micam_amu_data, micam_amu_data);

#endif
