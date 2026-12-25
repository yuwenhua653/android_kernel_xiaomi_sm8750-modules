// SPDX-License-Identifier: GPL-2.0-only
/* Annibale 4K reclaim policy shared by AOSP and HyperOS. */
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/sched/signal.h>
#include <linux/swap.h>
#include <linux/uaccess.h>
#include <linux/vmstat.h>
#include <trace/hooks/vmscan.h>
#include "scene_policy.h"

static int background = 160;
static int direct = 60;
static unsigned int threshold = 10 * SCENE_THRESHOLD_UNIT;
static bool os4_foreground;
static struct proc_dir_entry *scene_dir;

static int set_weight(const char *arg, const struct kernel_param *kp)
{
	int value, err = kstrtoint(arg, 10, &value);

	if (err)
		return err;
	if (value < 0 || value > SCENE_MAX)
		return -ERANGE;
	WRITE_ONCE(*(int *)kp->arg, value);
	return 0;
}

static int get_weight(char *buf, const struct kernel_param *kp)
{
	return scnprintf(buf, PAGE_SIZE, "%d\n", READ_ONCE(*(int *)kp->arg));
}

static const struct kernel_param_ops weight_ops = {
	.set = set_weight,
	.get = get_weight,
};

module_param_cb(kswapd_vm_swappiness, &weight_ops, &background, 0644);
module_param_cb(vm_swappiness, &weight_ops, &direct, 0644);
__MODULE_PARM_TYPE(kswapd_vm_swappiness, "int");
__MODULE_PARM_TYPE(vm_swappiness, "int");
module_param(os4_foreground, bool, 0644);
MODULE_PARM_DESC(os4_foreground, "Prefer file reclaim for foreground tasks on HyperOS 4");

static void tune_scene(void *unused, int *swappiness)
{
	bool daemon = current_is_kswapd();
	bool prefer_file = false;
	unsigned long inactive = 0;

	if (!daemon && READ_ONCE(os4_foreground)) {
		char thread[TASK_COMM_LEN], leader[TASK_COMM_LEN];
		int i;

		/* Reclaim can run with task_lock held. Avoid taking it again.
		 * comm is always NUL-terminated, even across a rename.
		 */
		rcu_read_lock();
		for (i = 0; i < TASK_COMM_LEN - 1; i++) {
			thread[i] = READ_ONCE(current->comm[i]);
			leader[i] = READ_ONCE(current->group_leader->comm[i]);
		}
		thread[i] = leader[i] = '\0';
		prefer_file = scene_prefer_file(true, thread, leader,
						READ_ONCE(current->signal->oom_score_adj));
		rcu_read_unlock();
		if (prefer_file)
			inactive = global_node_page_state(NR_INACTIVE_FILE);
	}
	*swappiness = scene_value(get_nr_swap_pages(), READ_ONCE(threshold),
				  daemon, READ_ONCE(background), READ_ONCE(direct),
				  prefer_file, inactive);
}

static ssize_t scene_read(struct file *file, char __user *out, size_t count,
			  loff_t *pos)
{
	char buf[160];
	int len;

	len = scnprintf(buf, sizeof(buf),
			"Tend to recycle file pages,s_anon_swappiness: %d\n"
			"h_anon_swappiness: %d\nfree_swap_threshold: %u\n",
			READ_ONCE(direct), READ_ONCE(background), READ_ONCE(threshold));
	return simple_read_from_buffer(out, count, pos, buf, len);
}

static ssize_t scene_write(struct file *file, const char __user *input,
			   size_t count, loff_t *pos)
{
	char buf[128], *key, *arg;
	unsigned int val;

	if (!count || count >= sizeof(buf))
		return -EINVAL;
	if (copy_from_user(buf, input, count))
		return -EFAULT;
	if (memchr(buf, '\0', count))
		return -EINVAL;
	buf[count] = '\0';
	arg = strim(buf);
	key = strsep(&arg, "=");
	if (!arg || kstrtouint(arg, 10, &val) || val > SCENE_MAX)
		return -EINVAL;
	if (!strcmp(key, "s_anon_swappiness"))
		WRITE_ONCE(direct, val);
	else if (!strcmp(key, "h_anon_swappiness"))
		WRITE_ONCE(background, val);
	else if (!strcmp(key, "free_swap_threshold"))
		WRITE_ONCE(threshold, val * SCENE_THRESHOLD_UNIT);
	else
		return -EINVAL;
	return count;
}

static const struct proc_ops scene_ops = {
	.proc_read = scene_read,
	.proc_write = scene_write,
	.proc_lseek = default_llseek,
};

static int __init scene_init(void)
{
	int err;

	BUILD_BUG_ON(PAGE_SHIFT != 12);
	scene_dir = proc_mkdir("mi_mem_swappiness", NULL);
	if (!scene_dir)
		return -ENOMEM;
	if (!proc_create("swappiness_para", 0644, scene_dir, &scene_ops)) {
		proc_remove(scene_dir);
		return -ENOMEM;
	}
	err = register_trace_android_vh_tune_swappiness(tune_scene, NULL);
	if (err)
		proc_remove(scene_dir);
	return err;
}

static void __exit scene_exit(void)
{
	unregister_trace_android_vh_tune_swappiness(tune_scene, NULL);
	tracepoint_synchronize_unregister();
	proc_remove(scene_dir);
}

module_init(scene_init);
module_exit(scene_exit);
MODULE_DESCRIPTION("Annibale scene-aware swap preference");
MODULE_LICENSE("GPL v2");
