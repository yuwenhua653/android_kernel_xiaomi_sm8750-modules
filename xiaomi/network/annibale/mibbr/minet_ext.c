// SPDX-License-Identifier: GPL-2.0-only
/*
 * Apply an administrator's policy on active TCP opens. TCP_CONGESTION must
 * run in process context, outside the connection's socket lock. Use a normal
 * refcounted file and socket, with bounded work and no private symbol lookup.
 */
#include <linux/file.h>
#include <linux/fs.h>
#include <linux/module.h>
#include <linux/workqueue.h>
#include <net/tcp.h>
#include <trace/hooks/net.h>
#include "mibbr_internal.h"

#define MAX_PENDING 128

struct change_work {
	struct work_struct work;
	struct file *file;
	struct sock *sk;
};

static struct workqueue_struct *change_wq;
static atomic_t pending = ATOMIC_INIT(0);

static void change_tcp_cc(struct work_struct *work)
{
	struct change_work *req = container_of(work, struct change_work, work);
	struct sock *sk = req->sk;
	char name[] = MIBBR_NAME;
	bool apply;
	int ret;

	/* tcp_set_state() invokes the hook before publishing ESTABLISHED. Wait
	 * for the handshake path to release its lock, and respect an explicit
	 * socket choice or a congestion algorithm locked by the route.
	 */
	lock_sock(sk);
	apply = sk->sk_state == TCP_ESTABLISHED && !sock_flag(sk, SOCK_DEAD) &&
		!inet_csk(sk)->icsk_ca_setsockopt && !inet_csk(sk)->icsk_ca_dst_locked;
	release_sock(sk);
	if (apply && is_mibbr_white_app(__kuid_val(sk->sk_uid))) {
		ret = tcp_setsockopt(sk, SOL_TCP, TCP_CONGESTION,
				     KERNEL_SOCKPTR(name), sizeof(name) - 1);
		if (ret)
			pr_debug_ratelimited("mibbr: TCP_CONGESTION returned %d\n", ret);
	}
	sock_put(sk);
	fput(req->file);
	kfree(req);
	atomic_dec(&pending);
}

static void on_state_change(void *unused, struct sock *sk,
			    enum tcp_state_change_reason reason, int state)
{
	struct change_work *req;
	struct file *file = NULL;

	if (reason != TCP_STATE_CHANGE_REASON_NORMAL || state != TCP_ESTABLISHED ||
	    sk->sk_state != TCP_SYN_SENT || !net_eq(sock_net(sk), &init_net) ||
	    !is_mibbr_white_app(__kuid_val(sk->sk_uid)))
		return;
	if (atomic_inc_return(&pending) > MAX_PENDING)
		goto drop;
	req = kmalloc(sizeof(*req), GFP_ATOMIC);
	if (!req)
		goto drop;

	/* Do not retain a closing or orphaned file. The file reference prevents
	 * a final socket release between the state check and tcp_setsockopt().
	 */
	read_lock_bh(&sk->sk_callback_lock);
	if (sk->sk_socket && sk->sk_socket->file && get_file_rcu(sk->sk_socket->file))
		file = sk->sk_socket->file;
	read_unlock_bh(&sk->sk_callback_lock);
	if (!file) {
		kfree(req);
		goto drop;
	}
	sock_hold(sk);
	req->sk = sk;
	req->file = file;
	INIT_WORK(&req->work, change_tcp_cc);
	queue_work(change_wq, &req->work);
	return;
drop:
	atomic_dec(&pending);
}

static int __init minet_ext_init(void)
{
	int ret;

	change_wq = alloc_workqueue("mibbr", WQ_UNBOUND, 4);
	if (!change_wq)
		return -ENOMEM;
	ret = mibbr_register();
	if (ret)
		goto destroy;
	ret = bbr_config_init();
	if (ret)
		goto unregister_cc;
	ret = register_trace_android_vh_tcp_state_change(on_state_change, NULL);
	if (!ret)
		return 0;
	mibbr_config_exit();
unregister_cc:
	mibbr_unregister();
destroy:
	destroy_workqueue(change_wq);
	return ret;
}

static void __exit minet_ext_exit(void)
{
	unregister_trace_android_vh_tcp_state_change(on_state_change, NULL);
	tracepoint_synchronize_unregister();
	destroy_workqueue(change_wq);
	mibbr_config_exit();
	mibbr_unregister();
}

module_init(minet_ext_init);
module_exit(minet_ext_exit);

MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("Xiaomi network extension for per-UID TCP congestion control");
