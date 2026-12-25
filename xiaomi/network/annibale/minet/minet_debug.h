/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef _MINET_DEBUG_H
#define _MINET_DEBUG_H
#include <linux/printk.h>
#define minet_dbg(fmt, ...) pr_debug("minet: " fmt "\n", ##__VA_ARGS__)
#define minet_info(fmt, ...) pr_debug("minet: " fmt "\n", ##__VA_ARGS__)
#define minet_err(fmt, ...) pr_err_ratelimited("minet: " fmt "\n", ##__VA_ARGS__)
#endif
