/* SPDX-License-Identifier: GPL-2.0-only */
/* Copyright (c) 2017-2019, The Linux Foundation. All rights reserved. */
#ifndef _CAM_LOG_H_
#define _CAM_LOG_H_

#include <linux/types.h>

#define MESSAGE_MAX 1024
#define KFIFO_COUNT 6

struct camlog_dev {
	uid_t writer_uid;
	pid_t writer_pid;
	char m_camlog_message[MESSAGE_MAX];
};

void camlog_send_message(void);

#endif
