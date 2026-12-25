// SPDX-License-Identifier: GPL-2.0-only
/* Adapted from Xiaomi MiCode dijun-v-oss, Power_ProcessFreeze. */
#include <linux/module.h>
#include "millet.h"

static int hs_sendmsg(struct task_struct *tsk, struct millet_data *data,
		      struct millet_sock *sk)
{
	data->msg_type = MSG_TO_USER;
	data->owner = HANDSHK_TYPE;
	return millet_sendto_user(tsk, data, sk);
}

static void hs_recv_hook(void *payload, unsigned int len)
{
	struct millet_data data = {};

	if (len == sizeof(struct millet_userconf))
		millet_sendmsg(HANDSHK_TYPE, current, &data);
}

static void hs_init_millet(struct millet_sock *sk)
{
	WRITE_ONCE(sk->mod[HANDSHK_TYPE].monitor, SIG_TYPE);
}

static int __init millet_hs_init(void)
{
	return millet_start(HANDSHK_TYPE, hs_recv_hook, hs_sendmsg, hs_init_millet);
}

static void __exit millet_hs_exit(void)
{
	unregister_millet_hook(HANDSHK_TYPE);
}

module_init(millet_hs_init);
module_exit(millet_hs_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet handshake via the signal monitor");
