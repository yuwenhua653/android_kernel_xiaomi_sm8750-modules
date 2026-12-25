// SPDX-License-Identifier: GPL-2.0-only
/* Based on Xiaomi perfmgr_remap.c. Never write the shared boost_freq. */
#include <linux/of_platform.h>
#include <soc/qcom/dcvs.h>
#include "perfmgr.h"
#include "perf_policy.h"

#if !IS_REACHABLE(CONFIG_QCOM_DCVS)
#error "perfmgr requires the QCOM DCVS provider"
#endif

struct perf_vote {
	enum dcvs_hw_type type;
	const struct perf_remap *map;
	bool registered;
	bool active;
	u32 maximum;
};

static struct perf_vote channels[] = {
	{ DCVS_DDR, ddr_map },
	{ DCVS_L3, l3_map },
};
static const char voter_name[] = "annibale-perfmgr";
static void expire_votes(struct work_struct *work);
static DECLARE_DELAYED_WORK(expiry, expire_votes);
static unsigned long expires;
static unsigned int release_retries;

/* The provider indexes votes by mask bit, including for one channel. */
static int update(struct perf_vote *vote, u32 ib)
{
	struct dcvs_freq votes[NUM_DCVS_HW_TYPES] = {};
	int ret;

	votes[vote->type].hw_type = vote->type;
	votes[vote->type].ib = ib;
	ret = qcom_dcvs_update_votes(voter_name, votes, BIT(vote->type), DCVS_SLOW_PATH);
	/* Even a failed commit can leave the provider's voter entry updated. */
	vote->active = ib || ret;
	return ret;
}

static void disable_ddr(int enabled)
{
	if (!enabled && channels[0].active)
		update(&channels[0], 0);
}

static void disable_l3(int enabled)
{
	if (!enabled && channels[1].active)
		update(&channels[1], 0);
}

PERF_CONTROL(d_boost, 0, 0, 1, disable_ddr);
PERF_CONTROL(l3freq_boost, 0, 0, 1, disable_l3);
PERF_INT(dcvs_timeout_ms, 1500, 1, 5000);

static int map_read(char *buf, const struct kernel_param *kp)
{
	const struct perf_remap *map = kp->arg;
	int i, n;

	n = scnprintf(buf, PAGE_SIZE, "CPU freq (kHz)\tMem freq (kHz)\n");
	for (i = 0; i < ARRAY_SIZE(ddr_map); i++)
		n += scnprintf(buf + n, PAGE_SIZE - n, "%14u\t%14u\n", map[i].cpu, map[i].memory);
	return n;
}

static const struct kernel_param_ops map_ops = { .get = map_read };
module_param_cb(d_table, &map_ops, (void *)ddr_map, 0444);
module_param_cb(l3freq_remap_table, &map_ops, (void *)l3_map, 0444);

void perf_ddr_release(void)
{
	int i;
	bool failed = false;

	for (i = 0; i < ARRAY_SIZE(channels); i++) {
		if (channels[i].active && update(&channels[i], 0)) {
			pr_warn_ratelimited("perfmgr: DCVS release failed for %u\n", channels[i].type);
			failed = true;
		}
	}
	if (failed && perf_online && release_retries < 3) {
		release_retries++;
		expires = jiffies + msecs_to_jiffies(50);
		mod_delayed_work(system_wq, &expiry, msecs_to_jiffies(50));
	}
}

static void expire_votes(struct work_struct *work)
{
	unsigned long now;

	mutex_lock(&perf_lock);
	now = jiffies;
	if (perf_online && time_before(now, expires))
		mod_delayed_work(system_wq, &expiry, expires - now);
	else
		perf_ddr_release();
	mutex_unlock(&perf_lock);
}

void perf_ddr_vote(unsigned int cpu_khz)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(channels); i++) {
		struct perf_vote *vote = &channels[i];
		u32 freq;

		if (!vote->registered || !(i ? l3freq_boost : d_boost))
			continue;
		freq = perf_target(cpu_khz, vote->map, ARRAY_SIZE(ddr_map), vote->maximum);
		if (update(vote, freq))
			update(vote, 0);
	}
	if (channels[0].active || channels[1].active) {
		unsigned long timeout = msecs_to_jiffies(dcvs_timeout_ms);

		release_retries = 0;
		expires = jiffies + timeout;
		mod_delayed_work(system_wq, &expiry, timeout);
	}
}

void perf_votes_stop(void)
{
	int i;

	cancel_delayed_work_sync(&expiry);
	perf_ddr_release();
	for (i = ARRAY_SIZE(channels) - 1; i >= 0; i--) {
		struct perf_vote *vote = &channels[i];

		if (vote->registered) {
			qcom_dcvs_unregister_voter(voter_name, vote->type, DCVS_SLOW_PATH);
			vote->registered = false;
		}
	}
}

int perf_votes_start(void)
{
	struct device_node *np;
	struct platform_device *pdev;
	int i, ret = -ENODEV;

	BUILD_BUG_ON(ARRAY_SIZE(ddr_map) != ARRAY_SIZE(l3_map));
	/* On this tree register_voter dereferences dcvs_data before a NULL check. */
	np = of_find_compatible_node(NULL, NULL, "qcom,dcvs");
	if (!np)
		return -ENODEV;
	pdev = of_find_device_by_node(np);
	of_node_put(np);
	if (!pdev)
		return -EPROBE_DEFER;
	device_lock(&pdev->dev);
	if (!pdev->dev.driver || strcmp(pdev->dev.driver->name, "qcom-dcvs"))
		goto out;
	for (i = 0; i < ARRAY_SIZE(channels); i++) {
		struct perf_vote *vote = &channels[i];
		u32 minimum;

		ret = qcom_dcvs_hw_minmax_get(vote->type, &minimum, &vote->maximum);
		if (!ret)
			ret = qcom_dcvs_register_voter(voter_name, vote->type, DCVS_SLOW_PATH);
		if (ret) {
			if (i && ret == -ENODEV && !l3freq_boost) {
				param_l3freq_boost.upper = 0;
				ret = 0;
			}
			break;
		}
		vote->registered = true;
	}
out:
	device_unlock(&pdev->dev);
	put_device(&pdev->dev);
	if (ret)
		perf_votes_stop();
	return ret;
}
