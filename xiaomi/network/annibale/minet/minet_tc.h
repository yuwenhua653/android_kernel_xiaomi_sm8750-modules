/* SPDX-License-Identifier: GPL-2.0-only */
/* minet: traffic-class limiter + in-module IDLETIMER copy (reconstructed from the OS4 stock minet.ko) */
#ifndef _MINET_TC_H_
#define _MINET_TC_H_

#include <linux/timer.h>
#include <linux/alarmtimer.h>
#include <linux/list.h>
#include <linux/mutex.h>
#include <linux/workqueue.h>
#include <linux/suspend.h>
#include <linux/skbuff.h>
#include <net/genetlink.h>

/* Internal timer state, not a userspace ABI. */
struct mi_idletimer_tg {
	struct list_head entry;
	struct alarm alarm;
	struct timer_list timer;
	struct work_struct work;
	char name[32];
	struct timespec64 delayed_timer_trigger;
	struct timespec64 last_modified_timer;
	struct timespec64 last_suspend_time;
	struct notifier_block pm_nb;
	int timeout;
	unsigned int refcnt;
	u8 timer_type;
	bool work_pending;
	bool send_nl_msg;
	bool active;
	uid_t uid;
	bool suspend_time_valid;
};

#define MI_IDLETIMER_LABEL_SIZE 28

typedef struct _mi_idletimer_tg_info {
	__u32 timeout;
	char label[MI_IDLETIMER_LABEL_SIZE];
	__u8 send_nl_msg;
	__u8 timer_type;
	char iface[16];
	__u8 mask[16];
	struct mi_idletimer_tg *timer __attribute__((aligned(8)));
} mi_idletimer_tg_info;

/* idletimer (minet_idletimer.c) */
int mi_idletimer_tg_checkentry_v1(mi_idletimer_tg_info *info);
unsigned int mi_idletimer_tg_target_v1(int *puid, struct mi_idletimer_tg *timer);
void mi_idletimer_tg_destroy_v1(struct mi_idletimer_tg *timer);

/* tc limiter (minet_tc.c) */
extern int m_tc_enable;
int minet_tc_limiter_init(void);
void minet_tc_limiter_finit(void);
void tl_after_filter_in(struct sk_buff *skb, u32 uid);
int add_tc_app(u32 uid_aid, u8 type);
int minet_set_tc_enable(void *data, int len, struct genl_info *info);
int minet_set_tc_list(void *data, int len, struct genl_info *info);
int minet_dump_tc_list(void *data, int len, struct genl_info *info);

/* netlink (minet_nl.c) */
int minet_nl_msg(void *data, int len, pid_t pid, u8 cmd, u8 attr);
int minet_nl_reply(void *data, int len, struct genl_info *info, u8 cmd, u8 attr);
int minet_idletimer_notify(void *data, int len);

#endif
