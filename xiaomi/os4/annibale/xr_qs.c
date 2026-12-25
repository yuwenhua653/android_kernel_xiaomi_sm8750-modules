// SPDX-License-Identifier: GPL-2.0-only
/* Optional frequency floor on schedutil. No CPU affinity or class rewrites. */
#include <linux/cpufreq.h>
#include <trace/hooks/sched.h>
#include "os4.h"
#include "control.h"

static bool enabled;
static unsigned int floor_limit = 768;
static atomic64_t changes = ATOMIC64_INIT(0);
static atomic64_t boosts = ATOMIC64_INIT(0);
module_param(enabled, bool, 0600);
module_param(floor_limit, uint, 0600);
MODULE_PARM_DESC(floor_limit, "Maximum OS4 hint in 1/1024 units, values over 768 disable it");

static int show_count(char *buf, const struct kernel_param *param)
{
	return sysfs_emit(buf, "%lld\n", atomic64_read(param->arg));
}
static const struct kernel_param_ops counter_ops = { .get = show_count };
module_param_cb(qos_updates, &counter_ops, &changes, 0400);
module_param_cb(freq_hints, &counter_ops, &boosts, 0400);

static int changed(struct notifier_block *nb, unsigned long level, void *data)
{
	atomic64_inc(&changes);
	return NOTIFY_OK;
}
static struct notifier_block observer = { .notifier_call = changed };

static void map_frequency(void *unused, unsigned long util, unsigned long freq,
			  unsigned long cap, unsigned long *next,
			  struct cpufreq_policy *policy, bool *update)
{
	unsigned int limit, floor, tier, group, cpu, vip;
	unsigned long hint;

	if (!READ_ONCE(enabled) || !policy || !next || !update)
		return;
	limit = READ_ONCE(floor_limit);
	if (!limit || limit > 768)
		return;
	cpu = raw_smp_processor_id();
	if (!cpumask_test_cpu(cpu, policy->cpus))
		return;

	tier = get_task_qos_lvl(current);
	vip = get_vip_prio(current);
	floor = tier == 1 ? 640 : (tier == 2 ? 512 : 0);
	if (vip)
		floor = max(floor, 384U + 32 * vip);
	if (plat_is_relaxed_rt(current))
		floor = max(floor, 512U);
	group = plat_sched_get_group_id(current);
	if (group && os_cpu_is_task_prefer_cpu(current, cpu)) {
		floor = max_t(unsigned int, floor, os_cpu_get_group_prefer_util(current));
		floor = max(floor, os4_game_floor(group));
	}

	hint = os4_freq_floor(util, cap, freq, *next, min(floor, limit));
	if (hint > *next) {
		*next = hint;
		*update = true;
		atomic64_inc(&boosts);
	}
}

static struct kobject *qs_root;
static ssize_t sched_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "QS_ENABLE:\t%d\n", READ_ONCE(enabled));
}

static ssize_t sched_store(struct kobject *obj, struct kobj_attribute *attr,
			   const char *buf, size_t count)
{
	bool state;
	int ret = os4_parse_switch(buf, count, 1, CAP_SYS_NICE, &state);

	if (ret)
		return ret;
	WRITE_ONCE(enabled, state);
	return count;
}

static struct kobj_attribute qs_attr = __ATTR(sched_enable, 0600, sched_show, sched_store);

static int __init qs_start(void)
{
	int ret = register_qievent_notifier(&observer);

	if (ret)
		return ret;
	ret = register_trace_android_vh_map_util_freq(map_frequency, NULL);
	if (!ret) {
		ret = os4_publish(&qs_root, "qos_sched", &qs_attr);
		if (!ret)
			return 0;
		unregister_trace_android_vh_map_util_freq(map_frequency, NULL);
		tracepoint_synchronize_unregister();
	}
	unregister_qievent_notifier(&observer);
	return ret;
}

static void __exit qs_stop(void)
{
	os4_unpublish(qs_root, &qs_attr);
	unregister_trace_android_vh_map_util_freq(map_frequency, NULL);
	tracepoint_synchronize_unregister();
	unregister_qievent_notifier(&observer);
}
module_init(qs_start);
module_exit(qs_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale bounded schedutil QoS, VIP and RTG hints");
