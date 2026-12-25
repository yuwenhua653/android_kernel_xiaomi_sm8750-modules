// SPDX-License-Identifier: GPL-2.0-only
/* Xiaomi MiCode dijun-v-oss oem_cgroup.c, adapted for 6.6.144. */
#include <linux/capability.h>
#include <linux/cgroup.h>
#include <linux/cred.h>
#include <linux/module.h>

/* This callback belongs only to the legacy freezer controller. It is not
 * a general cgroup migration hook. No state needs rolling back on failure.
 */
static int millet_can_attach(struct cgroup_taskset *tset)
{
	struct cgroup_subsys_state *css;
	struct task_struct *task;

	lockdep_assert_held(&cgroup_mutex);
	cgroup_taskset_for_each(task, css, tset) {
		if (!css || css->ss != &freezer_cgrp_subsys || task == current)
			continue;
		if (__kuid_val(current_euid()) != 1000 && !capable(CAP_SYS_ADMIN))
			return -EPERM;
	}
	return 0;
}

/* In this kernel cgroup_migrate_execute() calls ->can_attach() under
 * cgroup_mutex. Taking the same lock on exit drains any active callback.
 * Do not replace an existing policy or touch ->attach()/->cancel_attach().
 */
static int __init oem_cgrp_init(void)
{
	int ret = 0;

	cgroup_lock();
	if (freezer_cgrp_subsys.can_attach || freezer_cgrp_subsys.cancel_attach)
		ret = -EBUSY;
	else
		freezer_cgrp_subsys.can_attach = millet_can_attach;
	cgroup_unlock();
	return ret;
}

static void __exit oem_cgrp_exit(void)
{
	cgroup_lock();
	if (freezer_cgrp_subsys.can_attach == millet_can_attach)
		freezer_cgrp_subsys.can_attach = NULL;
	cgroup_unlock();
}

module_init(oem_cgrp_init);
module_exit(oem_cgrp_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Millet legacy freezer attachment permissions");
