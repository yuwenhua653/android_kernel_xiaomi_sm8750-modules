/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Copyright (C) 2024.
 * Xiaomi MiCode bixi-v-oss drivers/xiaomi/hangdetect/hang_detect.h
 */
#ifndef ANNIBALE_HANG_DETECT_H
#define ANNIBALE_HANG_DETECT_H

#include <linux/ioctl.h>
#include <linux/sched.h>

#define HD_INTER 30
#define HANG_KICK _IOR('p', 0x0A, int)
#define HANG_SET_SF_STATE _IOR('p', 0x0C, long long)
#define HANG_GET_SF_STATE _IOW('p', 0x0D, long long)
#define HANG_ADD_WHITE_LIST _IOR('p', 0x13, char [TASK_COMM_LEN])
#define HANG_DEL_WHITE_LIST _IOR('p', 0x14, char [TASK_COMM_LEN])

#endif
