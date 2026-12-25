/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MIBBR_INTERNAL_H
#define MIBBR_INTERNAL_H

#include <linux/types.h>

#define MIBBR_NAME "mibbr"

int mibbr_register(void);
void mibbr_unregister(void);
bool is_mibbr_white_app(u32 uid);
int bbr_config_init(void);
void mibbr_config_exit(void);

#endif
