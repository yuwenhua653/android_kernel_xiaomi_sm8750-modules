// SPDX-License-Identifier: GPL-2.0-only
/* Defer a single non-root memcg reclaim request after a stalled QoS allocation. */
#include <linux/memcontrol.h>
#include <linux/swap.h>
#include <linux/workqueue.h>
#include <trace/hooks/mm.h>
#include "os4.h"
#include "control.h"

static bool enabled;
static unsigned long pages_reclaimed;
static unsigned long requests;
module_param(enabled, bool, 0600);
module_param(pages_reclaimed, ulong, 0444);
module_param(requests, ulong, 0444);

static DEFINE_SPINLOCK(refill_lock);
static cpumask_t refill_mask;
static struct mem_cgroup *pending;
static unsigned long next_request;

static int set_cpus(const char *value, const struct kernel_param *kp)
{
	cpumask_t mask;
	unsigned long flags;

	if (!value || cpulist_parse(value, &mask) || cpumask_empty(&mask) ||
	    !cpumask_subset(&mask, cpu_possible_mask))
		return -EINVAL;
	spin_lock_irqsave(&refill_lock, flags);
	cpumask_copy(&refill_mask, &mask);
	spin_unlock_irqrestore(&refill_lock, flags);
	return 0;
}

static int get_cpus(char *buf, const struct kernel_param *kp)
{
	cpumask_t mask;
	unsigned long flags;

	spin_lock_irqsave(&refill_lock, flags);
	cpumask_copy(&mask, &refill_mask);
	spin_unlock_irqrestore(&refill_lock, flags);
	return scnprintf(buf, PAGE_SIZE, "%*pbl\n", cpumask_pr_args(&mask));
}

static const struct kernel_param_ops cpu_ops = { .set = set_cpus, .get = get_cpus };
module_param_cb(refill_cpus, &cpu_ops, NULL, 0644);
MODULE_PARM_DESC(refill_cpus, "Eligible CPUs for deferred memcg reclaim");

static void run_refill(struct work_struct *work)
{
	struct mem_cgroup *target;
	unsigned long flags, freed;

	spin_lock_irqsave(&refill_lock, flags);
	target = pending;
	spin_unlock_irqrestore(&refill_lock, flags);

	if (READ_ONCE(enabled) && !css_is_dying(&target->css)) {
		/* One cluster target, no swap, filesystem or block I/O request. */
		freed = try_to_free_mem_cgroup_pages(target, SWAP_CLUSTER_MAX, GFP_NOIO,
						    MEMCG_RECLAIM_PROACTIVE);
		WRITE_ONCE(pages_reclaimed, pages_reclaimed + freed);
		WRITE_ONCE(requests, requests + 1);
	}
	css_put(&target->css);
	spin_lock_irqsave(&refill_lock, flags);
	pending = NULL;
	spin_unlock_irqrestore(&refill_lock, flags);
}
static DECLARE_WORK(refill, run_refill);

static void reclaim_exit(void *unused, unsigned long progress, int retries)
{
	struct mem_cgroup *target;
	unsigned long flags;
	unsigned int cpu;

	if (!READ_ONCE(enabled) || progress || !current->mm ||
	    (current->flags & (PF_KTHREAD | PF_EXITING)) || !is_qos_task(current))
		return;
	rcu_read_lock();
	target = mem_cgroup_from_task(current);
	if (!target || mem_cgroup_is_root(target) || !css_tryget_online(&target->css)) {
		rcu_read_unlock();
		return;
	}
	rcu_read_unlock();

	spin_lock_irqsave(&refill_lock, flags);
	if (pending || time_before(jiffies, next_request))
		goto drop;
	cpu = cpumask_first_and(&refill_mask, cpu_active_mask);
	if (cpu >= nr_cpu_ids)
		goto drop;
	pending = target;
	if (!queue_work_on(cpu, system_wq, &refill)) {
		pending = NULL;
		goto drop;
	}
	next_request = jiffies + HZ;
	spin_unlock_irqrestore(&refill_lock, flags);
	return;
drop:
	spin_unlock_irqrestore(&refill_lock, flags);
	css_put(&target->css);
}

static struct kobject *reclaim_root;
static ssize_t info_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "enable_flags: 0x%x\nrequests: %lu\npages_reclaimed: %lu\n",
			  READ_ONCE(enabled) ? 2 : 0, READ_ONCE(requests), READ_ONCE(pages_reclaimed));
}

static ssize_t info_store(struct kobject *obj, struct kobj_attribute *attr,
			  const char *buf, size_t count)
{
	const size_t prefix = sizeof("enable ") - 1;
	bool state;
	int ret;

	if (count <= prefix || memcmp(buf, "enable ", prefix))
		return -EINVAL;
	ret = os4_parse_switch(buf + prefix, count - prefix, 2, CAP_SYS_RESOURCE, &state);
	if (ret)
		return ret;
	WRITE_ONCE(enabled, state);
	return count;
}

static struct kobj_attribute info_attr = __ATTR(info, 0600, info_show, info_store);

static int __init reclaim_start(void)
{
	int ret;

	if (cpumask_empty(&refill_mask))
		cpumask_copy(&refill_mask, cpu_possible_mask);
	next_request = jiffies;
	ret = os4_publish(&reclaim_root, "mi_reclaim", &info_attr);
	if (ret)
		return ret;
	ret = register_trace_android_vh_mm_direct_reclaim_exit(reclaim_exit, NULL);
	if (ret)
		os4_unpublish(reclaim_root, &info_attr);
	return ret;
}

static void __exit reclaim_stop(void)
{
	os4_unpublish(reclaim_root, &info_attr);
	WRITE_ONCE(enabled, false);
	unregister_trace_android_vh_mm_direct_reclaim_exit(reclaim_exit, NULL);
	tracepoint_synchronize_unregister();
	flush_work(&refill);
}
module_init(reclaim_start);
module_exit(reclaim_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale rate-limited deferred memory reclaim for QoS tasks");
