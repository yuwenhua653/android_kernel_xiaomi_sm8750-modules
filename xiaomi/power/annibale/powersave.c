// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (C) 2024 Xiaomi Inc.
 * Annibale port of drivers/mihw/powersave from MiCode bixi-v-oss.
 */
#include <linux/cpu.h>
#include <linux/cpufreq.h>
#include <linux/module.h>
#include <linux/pm_qos.h>
#include <linux/sort.h>
#include "power_policy.h"

struct limit_domain {
	struct cpufreq_policy *policy;
	struct freq_qos_request request;
	int applied;
};

static struct limit_domain domains[POWER_CPUS];
static DEFINE_MUTEX(limit_lock);
static struct kobject *ps_dir;
static unsigned int limits[POWER_CPUS] = { [0 ... POWER_CPUS - 1] = 100 };
static char limit_buf[LIMIT_LENGTH];
static bool boosted;

static void release_domain(struct limit_domain *d)
{
	if (d->policy) {
		freq_qos_remove_request(&d->request);
		d->policy = NULL;
		d->applied = FREQ_QOS_MAX_DEFAULT_VALUE;
	}
}

/* Driver removal runs before the policy's QoS constraints are torn down. */
static int policy_event(struct notifier_block *nb, unsigned long event, void *arg)
{
	int i;

	if (event != CPUFREQ_REMOVE_POLICY)
		return NOTIFY_DONE;
	mutex_lock(&limit_lock);
	for (i = 0; i < POWER_CPUS; i++)
		if (domains[i].policy == arg)
			release_domain(&domains[i]);
	mutex_unlock(&limit_lock);
	return NOTIFY_OK;
}

static struct notifier_block policy_nb = { .notifier_call = policy_event };

static int descending(const void *a, const void *b)
{
	unsigned int lhs = *(const unsigned int *)a;
	unsigned int rhs = *(const unsigned int *)b;

	return (lhs < rhs) - (lhs > rhs);
}

static int get_cap(struct cpufreq_policy *policy, unsigned int percent)
{
	struct cpufreq_frequency_table *entry;
	unsigned int *table, n = 0, unique = 0, i;
	int count, cap;

	if (percent == 100)
		return FREQ_QOS_MAX_DEFAULT_VALUE;
	if (!policy->freq_table)
		return -EOPNOTSUPP;
	count = cpufreq_table_count_valid_entries(policy);
	if (count <= 0 || count > 4096)
		return -EINVAL;
	table = kcalloc(count, sizeof(*table), GFP_KERNEL);
	if (!table)
		return -ENOMEM;
	cpufreq_for_each_valid_entry(entry, policy->freq_table) {
		if (n < count && entry->frequency && entry->frequency <= INT_MAX)
			table[n++] = entry->frequency;
	}
	sort(table, n, sizeof(*table), descending, NULL);
	for (i = 0; i < n; i++)
		if (!unique || table[unique - 1] != table[i])
			table[unique++] = table[i];
	cap = unique ? (int)table[cap_index(unique, percent)] : -EINVAL;
	kfree(table);
	return cap;
}

/* Only install a MAX request for a user-selected policy. Boost lifts our
 * cap temporarily and cannot override other clients, including thermal.
 */
static int apply_limits(const unsigned int *rates, bool boost)
{
	int target[POWER_CPUS], previous[POWER_CPUS];
	unsigned int cpu, first;
	int i, ret = 0;

	lockdep_assert_held(&limit_lock);
	for (i = 0; i < POWER_CPUS; i++)
		target[i] = FREQ_QOS_MAX_DEFAULT_VALUE;
	for (cpu = 0; cpu < POWER_CPUS && !boost; cpu++) {
		struct cpufreq_policy *policy;
		struct limit_domain *d;
		int cap;

		if (rates[cpu] == 100)
			continue;
		if (cpu >= nr_cpu_ids || !cpu_possible(cpu))
			return -EINVAL;
		policy = cpufreq_cpu_get(cpu);
		if (!policy)
			return -EAGAIN;
		first = cpumask_first(policy->related_cpus);
		if (first >= POWER_CPUS) {
			cpufreq_cpu_put(policy);
			return -EINVAL;
		}
		d = &domains[first];
		cap = get_cap(policy, rates[cpu]);
		if (cap < 0) {
			ret = cap;
		} else if (d->policy && d->policy != policy) {
			ret = -EBUSY;
		} else if (!d->policy) {
			d->applied = FREQ_QOS_MAX_DEFAULT_VALUE;
			ret = freq_qos_add_request(&policy->constraints, &d->request,
						   FREQ_QOS_MAX, d->applied);
			if (ret >= 0)
				d->policy = policy;
		}
		cpufreq_cpu_put(policy);
		if (ret < 0)
			return ret;
		target[first] = min(target[first], cap);
	}
	for (i = 0; i < POWER_CPUS; i++) {
		struct limit_domain *d = &domains[i];

		previous[i] = d->applied;
		if (!d->policy || d->applied == target[i])
			continue;
		ret = freq_qos_update_request(&d->request, target[i]);
		if (ret < 0)
			goto rollback;
		d->applied = target[i];
	}
	return 0;

rollback:
	while (--i >= 0) {
		struct limit_domain *d = &domains[i];

		if (!d->policy || d->applied == previous[i])
			continue;
		if (freq_qos_update_request(&d->request, previous[i]) >= 0)
			d->applied = previous[i];
		else
			release_domain(d);
	}
	return ret;
}

static ssize_t limit_buf_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	ssize_t len;

	mutex_lock(&limit_lock);
	len = sysfs_emit(buf, "%s", limit_buf);
	mutex_unlock(&limit_lock);
	return len;
}

static ssize_t limit_buf_store(struct kobject *obj, struct kobj_attribute *attr,
			       const char *buf, size_t count)
{
	unsigned int rates[POWER_CPUS];
	int err = parse_limits(buf, count, rates);

	if (err)
		return err;
	cpus_read_lock();
	mutex_lock(&limit_lock);
	err = apply_limits(rates, boosted);
	if (!err) {
		memcpy(limits, rates, sizeof(limits));
		memcpy(limit_buf, buf, count);
		limit_buf[count] = '\0';
	}
	mutex_unlock(&limit_lock);
	cpus_read_unlock();
	return err ? err : count;
}

static ssize_t boost_show(struct kobject *obj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", READ_ONCE(boosted));
}

static ssize_t boost_store(struct kobject *obj, struct kobj_attribute *attr,
			   const char *buf, size_t count)
{
	unsigned int val;
	int err;

	if (kstrtouint(buf, 10, &val) || val > 1)
		return -EINVAL;
	cpus_read_lock();
	mutex_lock(&limit_lock);
	err = apply_limits(limits, val);
	if (!err)
		WRITE_ONCE(boosted, val);
	mutex_unlock(&limit_lock);
	cpus_read_unlock();
	return err ? err : count;
}

static struct kobj_attribute limit_attr = __ATTR(limit_buf, 0664, limit_buf_show, limit_buf_store);
static struct kobj_attribute boost_attr = __ATTR(boost, 0664, boost_show, boost_store);
static struct attribute *ps_attrs[] = { &limit_attr.attr, &boost_attr.attr, NULL };
ATTRIBUTE_GROUPS(ps);

static int __init ps_init(void)
{
	int ret;

	ps_dir = kobject_create_and_add("powersave", NULL);
	if (!ps_dir)
		return -ENOMEM;
	ret = cpufreq_register_notifier(&policy_nb, CPUFREQ_POLICY_NOTIFIER);
	if (ret)
		goto put;
	ret = sysfs_create_groups(ps_dir, ps_groups);
	if (!ret)
		return 0;
	cpufreq_unregister_notifier(&policy_nb, CPUFREQ_POLICY_NOTIFIER);
put:
	kobject_put(ps_dir);
	return ret;
}

static void __exit ps_exit(void)
{
	int i;

	sysfs_remove_groups(ps_dir, ps_groups);
	mutex_lock(&limit_lock);
	for (i = 0; i < POWER_CPUS; i++)
		release_domain(&domains[i]);
	mutex_unlock(&limit_lock);
	cpufreq_unregister_notifier(&policy_nb, CPUFREQ_POLICY_NOTIFIER);
	kobject_put(ps_dir);
}

module_init(ps_init);
module_exit(ps_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale CPU frequency QoS caps");
