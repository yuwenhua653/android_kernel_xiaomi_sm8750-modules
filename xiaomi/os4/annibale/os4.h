/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_OS4_H
#define ANNIBALE_OS4_H

#include <linux/module.h>
#include <linux/notifier.h>
#include <linux/sched/task.h>
#include <linux/uaccess.h>
#include "policy.h"

typedef int (*os4_handler)(void __user *arg);
struct os4_command {
	unsigned int cmd;
	os4_handler fn;
};

int register_perf_actuator(unsigned int cmd, os4_handler fn);
int unregister_perf_actuator(unsigned int cmd);
int register_xr_fbt(unsigned int cmd, os4_handler fn);
int unregister_xr_fbt(unsigned int cmd);

static inline int os4_commands(const struct os4_command *table, unsigned int n,
			       bool fbt, bool install)
{
	unsigned int i = 0;
	int ret = 0;

	if (install) {
		for (; i < n; ++i) {
			ret = fbt ? register_xr_fbt(table[i].cmd, table[i].fn) :
				register_perf_actuator(table[i].cmd, table[i].fn);
			if (ret)
				break;
		}
		if (i == n)
			return 0;
	} else {
		i = n;
	}
	while (i) {
		--i;
		if (fbt)
			unregister_xr_fbt(table[i].cmd);
		else
			unregister_perf_actuator(table[i].cmd);
	}
	return ret;
}

struct task_struct *os4_get_task(pid_t pid);
unsigned int os4_read(struct task_struct *task, enum os4_field field);
int os4_update(struct task_struct **tasks, unsigned int nr,
	       enum os4_field field, unsigned int val);
void os4_reset(enum os4_field field, int match);
static inline int os4_set(struct task_struct *p, enum os4_field field, unsigned int val)
{
	return os4_update(&p, 1, field, val);
}

int plat_sched_set_group_id(struct task_struct *p, unsigned int id);
unsigned int plat_sched_get_group_id(struct task_struct *p);
bool plat_is_relaxed_rt(struct task_struct *p);
void os4_game_hint(unsigned int group, unsigned int floor, u64 expires);
unsigned int os4_game_floor(unsigned int group);
void mi_set_flt_target_delta(int delta);
void os_cpu_get_group_prefer_cpus(struct task_struct *p, struct cpumask *mask);
unsigned long os_cpu_get_group_prefer_util(struct task_struct *p);
bool os_cpu_is_task_prefer_cpu(struct task_struct *p, unsigned int cpu);
bool os_cpu_can_migrate_task(struct task_struct *p, unsigned int src, unsigned int dst);
int get_vip_prio(struct task_struct *p);
bool is_vip_task(struct task_struct *p);
int set_vip_prio(struct task_struct *p, int prio, bool permanent);
void inherit_vip_prio(struct task_struct *src, struct task_struct *dst);
void restore_vip_prio(struct task_struct *p);

int register_qievent_notifier(struct notifier_block *nb);
int unregister_qievent_notifier(struct notifier_block *nb);
u32 get_static_qos_lvl(struct task_struct *p);
int get_proc_static_qos_lvl(struct task_struct *p);
u32 get_qos_lvl(struct task_struct *p);
u32 get_task_qos_lvl(struct task_struct *p);
bool is_qos_task(struct task_struct *p);
int kern_qi_set_qos(struct task_struct *p, u32 qos);
#endif
