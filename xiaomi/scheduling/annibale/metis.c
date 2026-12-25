// SPDX-License-Identifier: GPL-2.0-only
/* A single bounded CPUFreq floor, exclusively on explicit frame requests. */
#include <linux/cpufreq.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pm_qos.h>
#include <linux/workqueue.h>

#include "annibale_sched.h"

static DEFINE_MUTEX(boost_lock);
static struct cpufreq_policy *held_policy;
static struct freq_qos_request floor_request;
static unsigned int floor_khz;
static unsigned int mi_boost_duration = 8;
static unsigned int mi_fboost_enable;
static unsigned long next_allowed;
static bool cooling;

static void release_floor(void)
{
	if (held_policy) {
		freq_qos_remove_request(&floor_request);
		cpufreq_cpu_put(held_policy);
		held_policy = NULL;
	}
}

static void expire_floor(struct work_struct *work)
{
	mutex_lock(&boost_lock);
	release_floor();
	mutex_unlock(&boost_lock);
}

static DECLARE_DELAYED_WORK(floor_expiry, expire_floor);

static int set_boost_control(const char *val, const struct kernel_param *kp)
{
	unsigned int value;
	int ret = kstrtouint(val, 10, &value);

	if (ret)
		return ret;
	if ((kp->arg == &mi_boost_duration && (!value || value > 50)) ||
	    (kp->arg == &mi_fboost_enable && value > 1) ||
	    (kp->arg == &floor_khz && value > INT_MAX))
		return -ERANGE;
	mutex_lock(&boost_lock);
	if (held_policy && value) {
		ret = -EBUSY;
	} else {
		*(unsigned int *)kp->arg = value;
		if (!value)
			release_floor();
	}
	mutex_unlock(&boost_lock);
	/* Parameter writers are serialized by the module parameter mutex. */
	if (!value)
		cancel_delayed_work_sync(&floor_expiry);
	return ret;
}

static const struct kernel_param_ops boost_control = {
	.set = set_boost_control,
	.get = param_get_uint,
};
module_param_cb(floor_khz, &boost_control, &floor_khz, 0600);
__MODULE_PARM_TYPE(floor_khz, "uint");
module_param_cb(mi_boost_duration, &boost_control, &mi_boost_duration, 0600);
__MODULE_PARM_TYPE(mi_boost_duration, "uint");
module_param_cb(mi_fboost_enable, &boost_control, &mi_fboost_enable, 0600);
__MODULE_PARM_TYPE(mi_fboost_enable, "uint");
MODULE_PARM_DESC(floor_khz, "Explicit minimum CPU frequency in kHz, 0 disables");
MODULE_PARM_DESC(mi_boost_duration, "CPUFreq request duration in ms, 1..50");
MODULE_PARM_DESC(mi_fboost_enable, "Allow bounded frame requests, 0 or 1");

/* Process context only. A new request cannot extend a pending one. */
int annibale_request_boost(u64 generation, unsigned int cpu)
{
	struct annibale_runtime now;
	struct cpufreq_policy *policy;
	int ret = -EACCES;

	if (cpu >= ANNIBALE_CPUS || cpu >= nr_cpu_ids)
		return -EINVAL;
	mutex_lock(&boost_lock);
	if (!mi_fboost_enable || !floor_khz)
		goto out;
	ret = -EBUSY;
	if (held_policy || (cooling && time_before(jiffies, next_allowed)))
		goto out;
	ret = -ESTALE;
	if (annibale_pkg_snapshot(&now) || now.generation != generation)
		goto out;
	ret = -ENODEV;
	policy = cpufreq_cpu_get(cpu);
	if (!policy)
		goto out;
	ret = -ERANGE;
	if (floor_khz < policy->cpuinfo.min_freq ||
	    floor_khz > policy->cpuinfo.max_freq ||
	    floor_khz > READ_ONCE(policy->max))
		goto put;
	ret = freq_qos_add_request(&policy->constraints, &floor_request,
				   FREQ_QOS_MIN, floor_khz);
	if (ret < 0)
		goto put;
	held_policy = policy;
	if (!schedule_delayed_work(&floor_expiry, msecs_to_jiffies(mi_boost_duration))) {
		release_floor();
		ret = -EBUSY;
		goto out;
	}
	/* At most one request per 100 ms, even if the caller submits a burst. */
	next_allowed = jiffies + msecs_to_jiffies(100);
	cooling = true;
	ret = 0;
	goto out;
put:
	cpufreq_cpu_put(policy);
out:
	mutex_unlock(&boost_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(annibale_request_boost);

static void __exit metis_exit(void)
{
	cancel_delayed_work_sync(&floor_expiry);
	mutex_lock(&boost_lock);
	release_floor();
	mutex_unlock(&boost_lock);
}

module_exit(metis_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale rate-limited frame CPUFreq requests");
