// SPDX-License-Identifier: GPL-2.0-only
/* Adapted from klarnet2009/dada-closed-modules, reconstructed/process_monitor. */
#include <linux/module.h>
#include "process_monitor.h"

static struct proc_dir_entry *pm_root;

char *pm_user_string(const char __user *buf, size_t count)
{
	char *text;

	if (!count || count > PM_INPUT_MAX)
		return ERR_PTR(-EINVAL);
	text = memdup_user_nul(buf, count);
	if (!IS_ERR(text) && memchr(text, '\0', count)) {
		kfree(text);
		return ERR_PTR(-EINVAL);
	}
	return text;
}

static int __init process_monitor_init(void)
{
	int ret;

	pm_root = proc_mkdir("process_monitor", NULL);
	if (!pm_root)
		return -ENOMEM;
	ret = init_signal_record(pm_root);
	if (ret)
		goto remove_root;
	ret = init_d_task(pm_root);
	if (!ret)
		return 0;
	exit_signal_record();
remove_root:
	proc_remove(pm_root);
	return ret;
}

static void __exit process_monitor_exit(void)
{
	exit_d_task();
	exit_signal_record();
	proc_remove(pm_root);
}

module_init(process_monitor_init);
module_exit(process_monitor_exit);
MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("Xiaomi process monitor for signals and blocked tasks");
