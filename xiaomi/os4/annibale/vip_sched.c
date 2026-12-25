// SPDX-License-Identifier: GPL-2.0-only
#include "os4.h"

struct vip_request {
	pid_t pid;
	u32 prio;
};
#define SET_VIP _IOW('x', 0x1e, struct vip_request)

int get_vip_prio(struct task_struct *p)
{
	return max(os4_read(p, VIP_BASE), os4_read(p, VIP_TEMP));
}
EXPORT_SYMBOL_GPL(get_vip_prio);

bool is_vip_task(struct task_struct *p)
{
	return get_vip_prio(p) != 0;
}
EXPORT_SYMBOL_GPL(is_vip_task);

int set_vip_prio(struct task_struct *p, int prio, bool permanent)
{
	return os4_set(p, permanent ? VIP_BASE : VIP_TEMP, prio);
}
EXPORT_SYMBOL_GPL(set_vip_prio);

void inherit_vip_prio(struct task_struct *src, struct task_struct *dst)
{
	int prio = get_vip_prio(src);

	if (prio > get_vip_prio(dst))
		set_vip_prio(dst, prio, false);
}
EXPORT_SYMBOL_GPL(inherit_vip_prio);

void restore_vip_prio(struct task_struct *p)
{
	os4_set(p, VIP_TEMP, 0);
}
EXPORT_SYMBOL_GPL(restore_vip_prio);

static int vip_request(void __user *arg)
{
	struct vip_request input;
	struct task_struct *p;
	int ret;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	if (input.prio > OS4_MAX_VIP)
		return -EINVAL;
	p = os4_get_task(input.pid);
	if (!p)
		return -ESRCH;
	ret = set_vip_prio(p, input.prio, true);
	put_task_struct(p);
	return ret;
}

static int __init vip_start(void)
{
	return register_perf_actuator(SET_VIP, vip_request);
}

static void __exit vip_stop(void)
{
	unregister_perf_actuator(SET_VIP);
	os4_reset(VIP_BASE, -1);
	os4_reset(VIP_TEMP, -1);
}
module_init(vip_start);
module_exit(vip_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale task VIP ranking for OSS QoS scheduling");
