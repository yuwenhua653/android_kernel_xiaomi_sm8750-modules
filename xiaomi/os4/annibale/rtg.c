// SPDX-License-Identifier: GPL-2.0-only
/* OS4 userspace groups. These hints are private to the OSS stack. */
#include "os4.h"

struct rtg_pair {
	int group;
	u32 value;
};
struct rtg_task {
	pid_t pid;
	int group;
};
struct rtg_batch {
	int group;
	u32 nr;
	pid_t pid[OS4_MAX_BATCH];
};

static struct {
	u32 cpus;
	u32 util;
} groups[OS4_NR_GROUPS];

void os_cpu_get_group_prefer_cpus(struct task_struct *p, struct cpumask *mask)
{
	unsigned int id = plat_sched_get_group_id(p);
	u32 cpus = READ_ONCE(groups[id].cpus);
	unsigned int cpu;

	if (!cpus) {
		cpumask_copy(mask, cpu_possible_mask);
		return;
	}
	cpumask_clear(mask);
	for_each_possible_cpu(cpu)
		if (cpu < 32 && (cpus & BIT(cpu)))
			cpumask_set_cpu(cpu, mask);
}
EXPORT_SYMBOL_GPL(os_cpu_get_group_prefer_cpus);

unsigned long os_cpu_get_group_prefer_util(struct task_struct *p)
{
	unsigned int id = plat_sched_get_group_id(p);

	return READ_ONCE(groups[id].util);
}
EXPORT_SYMBOL_GPL(os_cpu_get_group_prefer_util);

bool os_cpu_is_task_prefer_cpu(struct task_struct *p, unsigned int cpu)
{
	unsigned int id = plat_sched_get_group_id(p);
	u32 cpus = READ_ONCE(groups[id].cpus);

	return cpu < nr_cpu_ids && cpu_possible(cpu) && (!cpus || (cpu < 32 && (cpus & BIT(cpu))));
}
EXPORT_SYMBOL_GPL(os_cpu_is_task_prefer_cpu);

bool os_cpu_can_migrate_task(struct task_struct *p, unsigned int src, unsigned int dst)
{
	if (dst >= nr_cpu_ids || !cpu_possible(dst))
		return false;
	return !os_cpu_is_task_prefer_cpu(p, src) || os_cpu_is_task_prefer_cpu(p, dst);
}
EXPORT_SYMBOL_GPL(os_cpu_can_migrate_task);

static int attach_one(void __user *arg)
{
	struct rtg_task input;
	struct task_struct *p;
	int ret;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	p = os4_get_task(input.pid);
	if (!p)
		return -ESRCH;
	ret = plat_sched_set_group_id(p, input.group);
	put_task_struct(p);
	return ret;
}

static int attach_batch(void __user *arg)
{
	struct rtg_batch input;
	struct task_struct *tasks[OS4_MAX_BATCH];
	unsigned int i;
	int ret = -ESRCH;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	if (!input.nr || input.nr > ARRAY_SIZE(tasks) || !os4_valid(GROUP, input.group))
		return -EINVAL;
	for (i = 0; i < input.nr; ++i) {
		tasks[i] = os4_get_task(input.pid[i]);
		if (!tasks[i])
			goto out;
	}
	ret = os4_update(tasks, input.nr, GROUP, input.group);
out:
	while (i)
		put_task_struct(tasks[--i]);
	return ret;
}

static int set_cpus(void __user *arg)
{
	struct rtg_pair input;
	unsigned int cpu;
	u32 valid = 0;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	if (input.group <= 0 || input.group >= OS4_NR_GROUPS)
		return -EINVAL;
	for_each_possible_cpu(cpu)
		if (cpu < 32)
			valid |= BIT(cpu);
	if (input.value & ~valid)
		return -EINVAL;
	WRITE_ONCE(groups[input.group].cpus, input.value);
	return 0;
}

static int set_util(void __user *arg)
{
	struct rtg_pair input;

	if (copy_from_user(&input, arg, sizeof(input)))
		return -EFAULT;
	if (input.group <= 0 || input.group >= OS4_NR_GROUPS ||
	    input.value > OS4_UTIL_SCALE)
		return -EINVAL;
	WRITE_ONCE(groups[input.group].util, input.value);
	return 0;
}

static int clear_group(void __user *arg)
{
	unsigned int id;

	if (copy_from_user(&id, arg, sizeof(id)))
		return -EFAULT;
	if (!id || id >= OS4_NR_GROUPS)
		return -EINVAL;
	WRITE_ONCE(groups[id].cpus, 0);
	WRITE_ONCE(groups[id].util, 0);
	os4_reset(GROUP, id);
	return 0;
}

static const struct os4_command commands[] = {
	{ _IOW('x', 2, struct rtg_task), attach_one },
	{ _IOW('x', 3, struct rtg_pair), set_cpus },
	{ _IOW('x', 4, struct rtg_pair), set_util },
	{ _IOW('x', 7, u32), clear_group },
	{ _IOW('x', 0x25, struct rtg_batch), attach_batch },
};

static int __init rtg_start(void)
{
	int ret = os4_commands(commands, ARRAY_SIZE(commands), false, true);

	if (ret)
		os4_reset(GROUP, -1);
	return ret;
}

static void __exit rtg_stop(void)
{
	os4_commands(commands, ARRAY_SIZE(commands), false, false);
	os4_reset(GROUP, -1);
}
module_init(rtg_start);
module_exit(rtg_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale related thread group task membership and scheduling hints");
