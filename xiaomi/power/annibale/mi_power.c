// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale suspend and sleep statistics. The public MiCode muyu-v-oss
 * power_debug interface is backed by the same-build QCOM_STATS driver.
 * Poll only on demand. Never retain firmware pointers or change PMIC state.
 */
#define pr_fmt(fmt) "mi_power: " fmt

#include <linux/device.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/pm_wakeup.h>
#include <linux/suspend.h>
#include <soc/qcom/qcom_stats.h>
#include "mi_power.h"

static struct class *power_class;
static struct device *power_device;
static u8 current_mode;
static u8 temperature_hint = 10;
static bool report_suspend;
static ktime_t prepared_at;
static bool prepared;

uint8_t mi_power_mode(void)
{
	return READ_ONCE(current_mode);
}
EXPORT_SYMBOL(mi_power_mode);

static ssize_t selector_store(u8 *target, u8 max, const char *buf, size_t count)
{
	u8 value;
	int ret;

	if (memchr(buf, '\0', count))
		return -EINVAL;
	ret = kstrtou8(buf, 10, &value);
	if (ret)
		return ret;
	if (value > max)
		return -ERANGE;
	WRITE_ONCE(*target, value);
	return count;
}

static ssize_t power_mode_show(const struct class *cls, const struct class_attribute *attr,
			       char *buf)
{
	return sysfs_emit(buf, "%u\n", mi_power_mode());
}

static ssize_t power_mode_store(const struct class *cls, const struct class_attribute *attr,
				const char *buf, size_t count)
{
	return selector_store(&current_mode, 4, buf, count);
}
static CLASS_ATTR_RW(power_mode);

static ssize_t temp_aware_show(const struct class *cls, const struct class_attribute *attr,
			       char *buf)
{
	return sysfs_emit(buf, "%u\n", READ_ONCE(temperature_hint));
}

static ssize_t temp_aware_store(const struct class *cls, const struct class_attribute *attr,
				const char *buf, size_t count)
{
	return selector_store(&temperature_hint, 9, buf, count);
}
static CLASS_ATTR_RW(temp_aware);

/* One optional timing line per suspend cycle, with no timer or wake lock. */
static int mi_pm_event(struct notifier_block *nb, unsigned long event, void *data)
{
	switch (event) {
	case PM_SUSPEND_PREPARE:
		prepared = READ_ONCE(report_suspend);
		if (prepared)
			prepared_at = ktime_get_boottime();
		break;
	case PM_POST_SUSPEND:
		if (prepared && READ_ONCE(report_suspend))
			pr_info("suspend cycle %lld ms\n",
				ktime_ms_delta(ktime_get_boottime(), prepared_at));
		prepared = false;
		break;
	}
	return NOTIFY_OK;
}

static struct notifier_block mi_pm_notifier = {
	.notifier_call = mi_pm_event,
};

static ssize_t debug_suspend_show(const struct class *cls, const struct class_attribute *attr,
				  char *buf)
{
	return sysfs_emit(buf, "0x%x\n", READ_ONCE(report_suspend));
}

static ssize_t debug_suspend_store(const struct class *cls, const struct class_attribute *attr,
				   const char *buf, size_t count)
{
	unsigned int flags;
	int ret;

	if (memchr(buf, '\0', count))
		return -EINVAL;
	ret = kstrtouint(buf, 0, &flags);
	if (ret)
		return ret;
	if (flags > 1)
		return -EOPNOTSUPP;
	WRITE_ONCE(report_suspend, !!flags);
	return count;
}
static CLASS_ATTR_RW(debug_suspend);

static ssize_t wakeup_device_list_show(const struct class *cls, const struct class_attribute *attr,
				       char *buf)
{
	struct wakeup_source *ws;
	int idx, len = 0;

	idx = wakeup_sources_read_lock();
	for_each_wakeup_source(ws) {
		unsigned long flags;
		bool active;

		spin_lock_irqsave(&ws->lock, flags);
		active = ws->active;
		spin_unlock_irqrestore(&ws->lock, flags);
		if (!active || !ws->name)
			continue;
		if (strnlen(ws->name, PAGE_SIZE) + len + 3 > PAGE_SIZE)
			break;
		len += sysfs_emit_at(buf, len, "%s ", ws->name);
	}
	wakeup_sources_read_unlock(idx);
	return len + sysfs_emit_at(buf, len, "\n");
}
static CLASS_ATTR_RO(wakeup_device_list);

static int show_sleep(char *buf, int offset, const char *name)
{
	struct qcom_sleep_snapshot s;
	char type[5] = {};
	int ret;

	ret = qcom_stats_read_sleep(name, &s);
	if (ret)
		return ret;
	memcpy(type, &s.stat_type, sizeof(s.stat_type));
	return sysfs_emit_at(buf, offset,
			     "%s:%s\nCount = %u\nLast Entered At = %llu\n"
			     "Last Exited At = %llu\nAccumulated Duration = %llu\n",
			     name, type, s.count, s.last_entered_at, s.last_exited_at,
			     s.accumulated);
}

static ssize_t subsystem_sleep_state_show(const struct class *cls,
					  const struct class_attribute *attr, char *buf)
{
	static const char * const names[] = {
		"apss", "modem", "wpss", "adsp", "adsp_island", "cdsp", "slpi",
		"gpu", "display", "slpi_island", "aosd", "cxsd", "ddr",
	};
	int len = 0, ret, i;

	for (i = 0; i < ARRAY_SIZE(names); i++) {
		ret = show_sleep(buf, len, names[i]);
		/* Optional SMEM entries may be absent or not allocated yet. */
		if (ret == -ENOENT || ret == -ENODEV || ret == -EOPNOTSUPP ||
		    ret == -ENODATA)
			continue;
		if (ret < 0)
			return ret;
		len += ret;
	}
	return len ? len : -ENODATA;
}
static CLASS_ATTR_RO(subsystem_sleep_state);

static ssize_t cxvt_state_show(const struct class *cls, const struct class_attribute *attr,
			       char *buf)
{
	struct qcom_stats_cx_vote_info votes[QCOM_STATS_CX_VOTES];
	int ret, i, len = 0;

	ret = cx_stats_get_ss_vote_info(ARRAY_SIZE(votes), votes);
	if (ret)
		return ret;
	/* Keep the spelling of the public Xiaomi parser interface. */
	for (i = 0; i < ARRAY_SIZE(votes); i++)
		len += sysfs_emit_at(buf, len, "owen DRV: %d, vote: %u \n", i, votes[i].level);
	return len;
}
static CLASS_ATTR_RO(cxvt_state);

static ssize_t ddrvt_state_show(const struct class *cls, const struct class_attribute *attr,
				char *buf)
{
	struct ddr_stats_ss_vote_info votes[QCOM_STATS_DDR_VOTES];
	int ret, i, len = 0;

	ret = ddr_stats_get_ss_vote_info(ARRAY_SIZE(votes), votes);
	if (ret)
		return ret;
	for (i = 0; i < ARRAY_SIZE(votes); i++)
		len += sysfs_emit_at(buf, len, "owner DRV: %d avg: %d peak: %d\n",
				     i, (int)votes[i].ab, (int)votes[i].ib);
	return len;
}
static CLASS_ATTR_RO(ddrvt_state);

static ssize_t llcvt_state_show(const struct class *cls, const struct class_attribute *attr,
				char *buf)
{
	struct llc_island_stats_active_scids scids;
	int ret, i, len = 0;

	ret = llc_stats_get_active_scids(&scids);
	if (ret)
		return ret;
	for (i = 0; i < NUM_MAX_SCID; i++) {
		if (scids.scid_count[i])
			len += sysfs_emit_at(buf, len, "LLC CLIENT: %d, vote: 0x%llx | ",
					     i, scids.scid_count[i]);
	}
	return len + sysfs_emit_at(buf, len, "status: 0x%llx \n", scids.cur_scid_status);
}
static CLASS_ATTR_RO(llcvt_state);

static const struct class_attribute * const power_attrs[] = {
	&class_attr_wakeup_device_list, &class_attr_debug_suspend,
	&class_attr_power_mode, &class_attr_temp_aware,
	&class_attr_subsystem_sleep_state, &class_attr_cxvt_state,
	&class_attr_ddrvt_state, &class_attr_llcvt_state,
};

static ssize_t sleep_stat_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return show_sleep(buf, 0, attr->attr.name);
}

static struct device_attribute sleep_attrs[] = {
	__ATTR(apss, 0444, sleep_stat_show, NULL),
	__ATTR(modem, 0444, sleep_stat_show, NULL),
	__ATTR(adsp, 0444, sleep_stat_show, NULL),
	__ATTR(adsp_island, 0444, sleep_stat_show, NULL),
	__ATTR(cdsp, 0444, sleep_stat_show, NULL),
	__ATTR(slpi, 0444, sleep_stat_show, NULL),
	__ATTR(slpi_island, 0444, sleep_stat_show, NULL),
	__ATTR(aosd, 0444, sleep_stat_show, NULL),
	__ATTR(cxsd, 0444, sleep_stat_show, NULL),
	__ATTR(ddr, 0444, sleep_stat_show, NULL),
};
static struct attribute *sleep_entries[ARRAY_SIZE(sleep_attrs) + 1];

static const struct attribute_group sleep_group = {
	.name = "qcom_sleep_stats",
	.attrs = sleep_entries,
};

static const struct attribute_group *sleep_groups[] = { &sleep_group, NULL };

static void mi_power_cleanup(int nr)
{
	while (nr)
		class_remove_file(power_class, power_attrs[--nr]);
	class_destroy(power_class);
	unregister_pm_notifier(&mi_pm_notifier);
}

static int __init mi_power_init(void)
{
	int i, ret;

	ret = register_pm_notifier(&mi_pm_notifier);
	if (ret)
		return ret;
	power_class = class_create("power_debug");
	if (IS_ERR(power_class)) {
		unregister_pm_notifier(&mi_pm_notifier);
		return PTR_ERR(power_class);
	}

	for (i = 0; i < ARRAY_SIZE(sleep_attrs); i++)
		sleep_entries[i] = &sleep_attrs[i].attr;
	for (i = 0; i < ARRAY_SIZE(power_attrs); i++) {
		ret = class_create_file(power_class, power_attrs[i]);
		if (ret)
			goto fail;
	}
	power_device = device_create_with_groups(power_class, NULL, 0, NULL, sleep_groups,
						 "mi_power_device");
	if (!IS_ERR(power_device))
		return 0;
	ret = PTR_ERR(power_device);
fail:
	mi_power_cleanup(i);
	return ret;
}
module_init(mi_power_init);

static void __exit mi_power_exit(void)
{
	device_unregister(power_device);
	mi_power_cleanup(ARRAY_SIZE(power_attrs));
}
module_exit(mi_power_exit);

MODULE_DESCRIPTION("Annibale on-demand subsystem power and suspend statistics");
MODULE_LICENSE("GPL");
