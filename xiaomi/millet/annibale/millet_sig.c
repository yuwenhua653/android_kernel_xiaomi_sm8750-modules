// SPDX-License-Identifier: GPL-2.0-only
/* Adapted from Xiaomi MiCode dijun-v-oss, Power_ProcessFreeze. */
#include <linux/module.h>
#include <linux/signal.h>
#include <trace/hooks/signal.h>
#include "millet.h"

static atomic_t last_report_task = ATOMIC_INIT(0);

void millet_sig(void *unused, int sig, struct task_struct *killer, struct task_struct *dst)
{
	struct millet_data data = {};

	if (!dst || (sig != SIGKILL && sig != SIGTERM && sig != SIGABRT && sig != SIGQUIT))
		return;
	data.pri[0] = sig;
	data.mod.k_priv.sig.reason = KILLED_BY_PRO;
	millet_sendmsg(SIG_TYPE, dst, &data);
}
EXPORT_SYMBOL_GPL(millet_sig);

static int signals_sendmsg(struct task_struct *tsk, struct millet_data *data,
			   struct millet_sock *sk)
{
	int pid, ret;

	if (!tsk)
		return -EINVAL;
	if (!frozen_task_group(tsk))
		return 0;
	pid = task_tgid_nr(tsk);
	if (atomic_xchg(&last_report_task, pid) == pid)
		return 0;
	data->mod.k_priv.sig.killed_pid = pid;
	data->uid = __kuid_val(task_uid(tsk));
	data->msg_type = MSG_TO_USER;
	data->owner = SIG_TYPE;
	ret = millet_sendto_user(tsk, data, sk);
	if (ret < 0)
		atomic_cmpxchg(&last_report_task, pid, 0);
	return ret;
}

static void sig_init_millet(struct millet_sock *sk)
{
	WRITE_ONCE(sk->mod[SIG_TYPE].monitor, SIG_TYPE);
}

static int __init sig_mod_init(void)
{
	int ret = millet_start(SIG_TYPE, NULL, signals_sendmsg, sig_init_millet);

	if (ret)
		return ret;
	ret = register_trace_android_vh_do_send_sig_info(millet_sig, NULL);
	if (ret)
		unregister_millet_hook(SIG_TYPE);
	return ret;
}

static void __exit sig_mod_exit(void)
{
	unregister_trace_android_vh_do_send_sig_info(millet_sig, NULL);
	tracepoint_synchronize_unregister();
	unregister_millet_hook(SIG_TYPE);
}

module_init(sig_mod_init);
module_exit(sig_mod_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet frozen process signal reporting");
