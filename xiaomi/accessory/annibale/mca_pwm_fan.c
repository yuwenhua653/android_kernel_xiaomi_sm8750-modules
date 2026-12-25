// SPDX-License-Identifier: GPL-2.0-only
/*
 * Xiaomi MCA PWM fan accessory. Offline source review only.
 * Community reconstruction for Dada, adapted to Annibale mca-oss headers.
 * No Annibale accessory binding or hardware behavior has been verified.
 */
#include <linux/module.h>
#include <linux/platform_device.h>
#include <linux/of.h>
#include <linux/of_device.h>
#include <linux/pwm.h>
#include <linux/regulator/consumer.h>
#include <linux/gpio.h>
#include <linux/of_gpio.h>
#include <linux/gpio/consumer.h>
#include <linux/workqueue.h>
#include <linux/mutex.h>
#include <linux/notifier.h>
#include <linux/string.h>
#include <linux/jiffies.h>
#include <linux/delay.h>
#include <mca/common/mca_log.h>
#include <mca/common/mca_event.h>
#include <mca/common/mca_hwid.h>
#include <mca/common/mca_parse_dts.h>
#include <mca/common/mca_sysfs.h>

#define MCA_LOG_TAG "xm_fan"

enum pwm_fan_sysfs_prop {
	FAN_PROP_FAN_SUPPORT = 0,
	FAN_PROP_PWM_DUTY,
	FAN_PROP_TARGET_LEVEL,
	FAN_PROP_REAL_SPEED,
	FAN_PROP_MAX,
};

enum pwm_fan_speed_level {
	FAN_SPEED_LEVEL_OFF = 0,
	FAN_SPEED_LEVEL_LOW,
	FAN_SPEED_LEVEL_MED,
	FAN_SPEED_LEVEL_HIGH,
	FAN_SPEED_LEVEL_TURBO,
	FAN_SPEED_LEVEL_MAX,
	FAN_SPEED_LEVEL_DBG_OFF = 100,
	FAN_SPEED_LEVEL_DBG_LOW,
	FAN_SPEED_LEVEL_DBG_MED,
	FAN_SPEED_LEVEL_DBG_HIGH,
	FAN_SPEED_LEVEL_DBG_TURBO,
};

struct pwm_fan_speed_adjust_cfg {
	unsigned int min_speed;
	unsigned int max_speed;
	unsigned int speed_gap_thres;
	unsigned int adjust_cnt_max;
	unsigned int duty_min;
	unsigned int duty_max;
};

struct pwm_fan_duty_speed_map {
	unsigned int duty;
	unsigned int speed;
};

#define FAN_DUTY_MAP_NUM 5

struct pwm_fan_ctx {
	char name[20];
	struct device *dev;
	struct mutex lock;
	struct regulator *ldo;
	struct notifier_block ldo_nb;
	struct pwm_device *pwm_dev;
	struct pwm_state fan_pwm_state;
	u8 fan_support;
	u8 fan_enabled;
	int gpio_shifter_en;
	unsigned int pwm_duty;
	bool stopping;
	bool sysfs_live;
	bool notifier_live;
	u32 pwm_freq;
	u32 ldo_type;
	u32 ldo_voltage_uv;
	unsigned int target_level;
	unsigned int target_level_dbg;
	unsigned int target_speed;
	unsigned int real_speed;
	unsigned int speed_adjust_cnt;
	unsigned int err_stat_report_cnt;
	atomic_t overcurrent;
	struct work_struct fault_work;
	struct pwm_fan_speed_adjust_cfg speed_adjust_cfg[1];
	struct pwm_fan_duty_speed_map duty_speed_map[FAN_DUTY_MAP_NUM];
	struct delayed_work speed_dynamic_adjust_work;
	struct delayed_work speed_detect_req_work;
	struct delayed_work ldo_status_detect_work;
};
static ssize_t fan_sysfs_show(struct device *dev, struct device_attribute *attr, char *buf);
static ssize_t fan_sysfs_store(struct device *dev, struct device_attribute *attr, const char *buf, size_t count);

static struct mca_sysfs_attr_info fan_sysfs_field_tbl[] = {
	mca_sysfs_attr_ro(fan_sysfs, 0444, FAN_PROP_FAN_SUPPORT, fan_support),
	mca_sysfs_attr_rw(fan_sysfs, 0664, FAN_PROP_PWM_DUTY, pwm_duty),
	mca_sysfs_attr_rw(fan_sysfs, 0664, FAN_PROP_TARGET_LEVEL, target_level),
	mca_sysfs_attr_rw(fan_sysfs, 0664, FAN_PROP_REAL_SPEED, real_speed),
};

static struct attribute *fan_sysfs_attrs[FAN_PROP_MAX + 1];

static const struct attribute_group fan_sysfs_attr_group = {
	.attrs = fan_sysfs_attrs,
};

static const struct pwm_fan_speed_adjust_cfg default_speed_adjust_cfg = { 0, 40000, 500, 30, 0, 100 };
static const struct pwm_fan_duty_speed_map default_duty_speed_map[FAN_DUTY_MAP_NUM] = {
	{ 0, 0 }, { 51, 12000 }, { 65, 14000 }, { 76, 16000 }, { 98, 19800 },
};

/* Do not substitute another board's properties when an explicit property
 * exists but is incomplete. Preserve the port's fallback data unchanged.
 */
static int fan_parse_dt(struct pwm_fan_ctx *ctx)
{
	struct device_node *np = ctx->dev->of_node;
	struct pwm_fan_speed_adjust_cfg *cfg = ctx->speed_adjust_cfg;
	int i, n, ret;

	ret = mca_parse_dts_u32(np, "pwm-freq", &ctx->pwm_freq, 37500);
	if ((ret && of_find_property(np, "pwm-freq", NULL)) || !ctx->pwm_freq ||
	    ctx->pwm_freq > NSEC_PER_SEC)
		return -EINVAL;
	ret = mca_parse_dts_u32(np, "ldo-type", &ctx->ldo_type, 0);
	if (ret && of_find_property(np, "ldo-type", NULL))
		return ret;
	ret = mca_parse_dts_u32(np, "ldo-voltage-microvolt", &ctx->ldo_voltage_uv, 3056000);
	if ((ret && of_find_property(np, "ldo-voltage-microvolt", NULL)) ||
	    !ctx->ldo_voltage_uv || ctx->ldo_voltage_uv > INT_MAX)
		return -EINVAL;

	if (of_find_property(np, "speed_adjust_cfg", NULL)) {
		n = mca_parse_dts_u32_count(np, "speed_adjust_cfg", 1, 6);
		if (n != 6)
			return -EINVAL;
		ret = mca_parse_dts_u32_array(np, "speed_adjust_cfg", (u32 *)cfg, n);
		if (ret)
			return ret;
	} else {
		*cfg = default_speed_adjust_cfg;
	}
	if (cfg->min_speed > cfg->max_speed || cfg->duty_min > cfg->duty_max ||
	    cfg->duty_max > 100 || !cfg->adjust_cnt_max)
		return -EINVAL;

	if (of_find_property(np, "duty_speed_map", NULL)) {
		n = mca_parse_dts_u32_count(np, "duty_speed_map", FAN_DUTY_MAP_NUM, 2);
		if (n != FAN_DUTY_MAP_NUM * 2)
			return -EINVAL;
		ret = mca_parse_dts_u32_array(np, "duty_speed_map", (u32 *)ctx->duty_speed_map, n);
		if (ret)
			return ret;
	} else {
		memcpy(ctx->duty_speed_map, default_duty_speed_map, sizeof(ctx->duty_speed_map));
	}
	if (ctx->duty_speed_map[FAN_SPEED_LEVEL_OFF].duty)
		return -EINVAL;
	for (i = 0; i < FAN_DUTY_MAP_NUM; i++)
		if (ctx->duty_speed_map[i].duty > 100)
			return -EINVAL;
	ctx->fan_pwm_state.period = DIV_ROUND_CLOSEST_ULL(NSEC_PER_SEC, ctx->pwm_freq);
	ctx->fan_pwm_state.enabled = false;
	ctx->fan_pwm_state.duty_cycle = 0;
	return 0;
}

static void fan_event(const char *value)
{
	struct mca_event_notify_data data = {
		.event = value,
		.event_len = strlen(value),
	};

	mca_event_report_uevent(&data);
}

/* All PWM and regulator operations are serialized by ctx->lock. */
static int fan_apply(struct pwm_fan_ctx *ctx, u32 duty)
{
	struct pwm_state state = ctx->fan_pwm_state;
	int ret;

	if (duty > 100)
		return -EINVAL;
	state.duty_cycle = div_u64(state.period * duty, 100);
	state.enabled = duty != 0;
	ret = pwm_apply_state(ctx->pwm_dev, &state);
	if (!ret) {
		ctx->fan_pwm_state = state;
		ctx->pwm_duty = duty;
	}
	return ret;
}

static int fan_power_off(struct pwm_fan_ctx *ctx)
{
	int ret, disable_ret;

	if (!ctx->fan_enabled)
		return 0;
	ret = fan_apply(ctx, 0);
	msleep(100);
	gpio_set_value_cansleep(ctx->gpio_shifter_en, 0);
	disable_ret = regulator_disable(ctx->ldo);
	if (!disable_ret) {
		ctx->fan_enabled = false;
		ctx->real_speed = 2;
	}
	if (ret || disable_ret)
		mca_log_err("stop failed, pwm=%d ldo=%d\n", ret, disable_ret);
	return ret ?: disable_ret;
}

static int fan_set_duty(struct pwm_fan_ctx *ctx, u32 duty)
{
	int ret;

	if (duty > 100)
		return -EINVAL;
	if (!duty)
		return fan_power_off(ctx);
	if (ctx->stopping || atomic_read(&ctx->overcurrent))
		return -EBUSY;
	if (ctx->fan_enabled)
		return fan_apply(ctx, duty);
	ret = regulator_set_voltage(ctx->ldo, ctx->ldo_voltage_uv, INT_MAX);
	if (ret)
		return ret;
	ret = regulator_enable(ctx->ldo);
	if (ret)
		return ret;
	ctx->fan_enabled = true;
	gpio_set_value_cansleep(ctx->gpio_shifter_en, 1);
	ret = fan_apply(ctx, 0);
	if (ret)
		goto undo;
	msleep(100);
	if (atomic_read(&ctx->overcurrent)) {
		ret = -EBUSY;
		goto undo;
	}
	ret = fan_apply(ctx, duty);
	if (!ret)
		return 0;
undo:
	fan_power_off(ctx);
	return ret;
}

static void fan_state_changed(struct pwm_fan_ctx *ctx)
{
	ctx->speed_adjust_cnt = 0;
	ctx->err_stat_report_cnt = 0;
	mod_delayed_work(system_wq, &ctx->speed_detect_req_work, msecs_to_jiffies(1000));
	if (ctx->ldo_type == 1)
		mod_delayed_work(system_wq, &ctx->ldo_status_detect_work, msecs_to_jiffies(2000));
}

static int fan_set_level(struct pwm_fan_ctx *ctx, u32 level)
{
	u32 debug = ctx->target_level_dbg;
	u32 target = ctx->target_level;
	bool was_enabled = ctx->fan_enabled;
	int ret;

	if (level < FAN_SPEED_LEVEL_MAX) {
		if (debug != FAN_SPEED_LEVEL_DBG_OFF)
			return -EBUSY;
		target = level;
	} else if (level == FAN_SPEED_LEVEL_DBG_OFF) {
		debug = FAN_SPEED_LEVEL_DBG_OFF;
		level = target;
	} else if (level > FAN_SPEED_LEVEL_DBG_OFF && level <= FAN_SPEED_LEVEL_DBG_TURBO) {
		debug = level;
		level -= FAN_SPEED_LEVEL_DBG_OFF;
	} else {
		return -EINVAL;
	}
	ret = fan_set_duty(ctx, ctx->duty_speed_map[level].duty);
	if (ret)
		return ret;

	ctx->target_level_dbg = debug;
	ctx->target_level = target;
	ctx->target_speed = ctx->duty_speed_map[level].speed;
	ctx->speed_adjust_cnt = 0;
	if (was_enabled != ctx->fan_enabled)
		fan_state_changed(ctx);
	if (ctx->fan_enabled)
		mod_delayed_work(system_wq, &ctx->speed_dynamic_adjust_work, msecs_to_jiffies(5000));
	else
		cancel_delayed_work(&ctx->speed_dynamic_adjust_work);
	return 0;
}

static void fan_request_speed(struct work_struct *work)
{
	struct pwm_fan_ctx *ctx = container_of(to_delayed_work(work),
					     struct pwm_fan_ctx, speed_detect_req_work);

	mutex_lock(&ctx->lock);
	if (!ctx->stopping)
		fan_event(ctx->fan_enabled ? "MCA_FAN_ENABLE=1" : "MCA_FAN_ENABLE=0");
	mutex_unlock(&ctx->lock);
}

static void fan_check_ldo(struct work_struct *work)
{
	struct pwm_fan_ctx *ctx = container_of(to_delayed_work(work),
					     struct pwm_fan_ctx, ldo_status_detect_work);

	mutex_lock(&ctx->lock);
	if (ctx->stopping || !ctx->fan_enabled ||
	    (!ctx->target_level && ctx->target_level_dbg == FAN_SPEED_LEVEL_DBG_OFF))
		goto out;
	/* The upstream reconstruction queries mode. Its interpretation as a
	 * diagnostic signal is unconfirmed for Annibale. Do not change rails.
	 */
	if (regulator_get_mode(ctx->ldo)) {
		ctx->err_stat_report_cnt++;
		fan_event("MCA_FAN_ERROR_INFO=FAN_LDO_ERROR");
	}
	if (ctx->err_stat_report_cnt <= 2)
		schedule_delayed_work(&ctx->ldo_status_detect_work, msecs_to_jiffies(2000));
out:
	mutex_unlock(&ctx->lock);
}

static void fan_adjust(struct work_struct *work)
{
	struct pwm_fan_ctx *ctx = container_of(to_delayed_work(work),
					     struct pwm_fan_ctx, speed_dynamic_adjust_work);
	const struct pwm_fan_speed_adjust_cfg *cfg = ctx->speed_adjust_cfg;
	s64 gap;
	int duty;

	mutex_lock(&ctx->lock);
	if (ctx->stopping || atomic_read(&ctx->overcurrent) || !ctx->fan_enabled ||
	    (!ctx->target_level && ctx->target_level_dbg == FAN_SPEED_LEVEL_DBG_OFF))
		goto out;
	if (ctx->real_speed == 2) {
		schedule_delayed_work(&ctx->speed_dynamic_adjust_work, msecs_to_jiffies(1000));
		goto out;
	}
	if (ctx->real_speed < cfg->min_speed || ctx->real_speed > cfg->max_speed) {
		fan_event("MCA_FAN_ERROR_INFO=SPEED_OUT_OF_RANGE");
		goto out;
	}
	gap = (s64)ctx->real_speed - ctx->target_speed;
	if (gap > cfg->speed_gap_thres)
		duty = (int)ctx->pwm_duty - 1;
	else if (gap < -(s64)cfg->speed_gap_thres)
		duty = (int)ctx->pwm_duty + 1;
	else {
		ctx->speed_adjust_cnt = 0;
		goto out;
	}
	if (++ctx->speed_adjust_cnt >= cfg->adjust_cnt_max) {
		fan_event("MCA_FAN_ERROR_INFO=SPEED_ADJUST_FAIL");
		goto out;
	}
	duty = clamp_t(int, duty, cfg->duty_min, cfg->duty_max);
	if (duty != ctx->pwm_duty && fan_set_duty(ctx, duty)) {
		fan_event("MCA_FAN_ERROR_INFO=SPEED_ADJUST_FAIL");
		goto out;
	}
	if (ctx->fan_enabled)
		schedule_delayed_work(&ctx->speed_dynamic_adjust_work, msecs_to_jiffies(2000));
out:
	mutex_unlock(&ctx->lock);
}

/* A regulator notifier can be called under a provider lock. Never call
 * back into the regulator layer or wait for a running worker here.
 */
static int fan_ldo_notify(struct notifier_block *nb, unsigned long event, void *data)
{
	struct pwm_fan_ctx *ctx = container_of(nb, struct pwm_fan_ctx, ldo_nb);

	if (!(event & REGULATOR_EVENT_OVER_CURRENT) || READ_ONCE(ctx->stopping))
		return NOTIFY_DONE;
	atomic_set(&ctx->overcurrent, 1);
	schedule_work(&ctx->fault_work);
	return NOTIFY_OK;
}

static void fan_fault(struct work_struct *work)
{
	struct pwm_fan_ctx *ctx = container_of(work, struct pwm_fan_ctx, fault_work);

	mutex_lock(&ctx->lock);
	if (!ctx->stopping) {
		cancel_delayed_work(&ctx->speed_dynamic_adjust_work);
		ctx->target_level_dbg = FAN_SPEED_LEVEL_DBG_OFF;
		ctx->target_level = 0;
		ctx->target_speed = 0;
		ctx->real_speed = 2;
		if (!fan_power_off(ctx))
			atomic_set(&ctx->overcurrent, 0);
		fan_event("MCA_FAN_ERROR_INFO=FAN_LDO_OCP");
		fan_state_changed(ctx);
	}
	mutex_unlock(&ctx->lock);
}

static ssize_t fan_sysfs_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct pwm_fan_ctx *ctx = dev_get_drvdata(dev);
	const struct mca_hwid *hwid = mca_get_hwid_info();
	struct mca_sysfs_attr_info *info;
	int value;

	info = mca_sysfs_lookup_attr(attr->attr.name, fan_sysfs_field_tbl, FAN_PROP_MAX);
	if (!info || !ctx)
		return -ENODEV;
	mutex_lock(&ctx->lock);
	switch (info->sysfs_attr_name) {
	case FAN_PROP_FAN_SUPPORT:
		value = ctx->fan_support &&
			!(hwid && hwid->product_name && !strcmp(hwid->product_name, "yanan"));
		break;
	case FAN_PROP_PWM_DUTY:
		value = ctx->pwm_duty;
		break;
	case FAN_PROP_TARGET_LEVEL:
		value = ctx->target_level_dbg == FAN_SPEED_LEVEL_DBG_OFF ?
			ctx->target_level : ctx->target_level_dbg - FAN_SPEED_LEVEL_DBG_OFF;
		break;
	case FAN_PROP_REAL_SPEED:
		value = ctx->real_speed;
		break;
	default:
		value = -EINVAL;
	}
	mutex_unlock(&ctx->lock);
	if (value < 0)
		return value;
	return sysfs_emit(buf, "%d\n", value);
}

static ssize_t fan_sysfs_store(struct device *dev, struct device_attribute *attr,
			       const char *buf, size_t count)
{
	struct pwm_fan_ctx *ctx = dev_get_drvdata(dev);
	struct mca_sysfs_attr_info *info;
	bool was_enabled;
	int value, ret;

	info = mca_sysfs_lookup_attr(attr->attr.name, fan_sysfs_field_tbl, FAN_PROP_MAX);
	if (!info || !ctx)
		return -ENODEV;
	ret = kstrtoint(buf, 10, &value);
	if (ret || value < 0)
		return -EINVAL;
	mutex_lock(&ctx->lock);
	if (ctx->stopping || !ctx->fan_support) {
		ret = -ENODEV;
		goto out;
	}
	switch (info->sysfs_attr_name) {
	case FAN_PROP_PWM_DUTY:
		was_enabled = ctx->fan_enabled;
		ret = fan_set_duty(ctx, value);
		if (!ret && was_enabled != ctx->fan_enabled)
			fan_state_changed(ctx);
		break;
	case FAN_PROP_TARGET_LEVEL:
		ret = fan_set_level(ctx, value);
		break;
	case FAN_PROP_REAL_SPEED:
		ctx->real_speed = value;
		break;
	default:
		ret = -EINVAL;
	}
out:
	mutex_unlock(&ctx->lock);
	return ret ? ret : count;
}

static void fan_stop(struct platform_device *pdev)
{
	struct pwm_fan_ctx *ctx = platform_get_drvdata(pdev);

	if (!ctx)
		return;
	mutex_lock(&ctx->lock);
	if (ctx->stopping) {
		mutex_unlock(&ctx->lock);
		return;
	}
	WRITE_ONCE(ctx->stopping, true);
	mutex_unlock(&ctx->lock);

	/* Close both producers before draining work. Never wait under lock. */
	if (ctx->sysfs_live)
		mca_sysfs_remove_link_group("hw_monitor", "pwm_fan", &pdev->dev,
					    &fan_sysfs_attr_group);
	if (ctx->notifier_live)
		devm_regulator_unregister_notifier(ctx->ldo, &ctx->ldo_nb);
	cancel_work_sync(&ctx->fault_work);
	cancel_delayed_work_sync(&ctx->speed_dynamic_adjust_work);
	cancel_delayed_work_sync(&ctx->speed_detect_req_work);
	cancel_delayed_work_sync(&ctx->ldo_status_detect_work);
	mutex_lock(&ctx->lock);
	fan_power_off(ctx);
	mutex_unlock(&ctx->lock);
}

static int fan_remove(struct platform_device *pdev)
{
	fan_stop(pdev);
	return 0;
}

static int fan_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct pwm_fan_ctx *ctx;
	int ret;

	/* The platform alias alone must not bind the generic hwmon fan. */
	if (!np || !of_device_is_compatible(np, "xm,xm-pwm-fan") ||
	    !of_device_is_available(np) || !of_find_property(np, "ldo-supply", NULL))
		return -ENODEV;
	ctx = devm_kzalloc(dev, sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;
	ctx->dev = dev;
	ctx->target_level_dbg = FAN_SPEED_LEVEL_DBG_OFF;
	ctx->real_speed = 2;
	mutex_init(&ctx->lock);
	INIT_WORK(&ctx->fault_work, fan_fault);
	INIT_DELAYED_WORK(&ctx->speed_detect_req_work, fan_request_speed);
	INIT_DELAYED_WORK(&ctx->ldo_status_detect_work, fan_check_ldo);
	INIT_DELAYED_WORK(&ctx->speed_dynamic_adjust_work, fan_adjust);
	platform_set_drvdata(pdev, ctx);

	ctx->pwm_dev = devm_fwnode_pwm_get(dev, of_fwnode_handle(np), NULL);
	if (IS_ERR(ctx->pwm_dev))
		return PTR_ERR(ctx->pwm_dev);
	pwm_get_state(ctx->pwm_dev, &ctx->fan_pwm_state);
	if (ctx->fan_pwm_state.enabled)
		return -EBUSY;
	ret = fan_parse_dt(ctx);
	if (ret)
		return ret;
	ctx->ldo = devm_regulator_get(dev, "ldo");
	if (IS_ERR(ctx->ldo))
		return PTR_ERR(ctx->ldo);
	/* An existing regulator vote is not owned by this device. */
	ret = regulator_is_enabled(ctx->ldo);
	if (ret)
		return ret < 0 ? ret : -EBUSY;
	ctx->gpio_shifter_en = of_get_named_gpio(np, "shifter_en", 0);
	if (ctx->gpio_shifter_en < 0)
		return ctx->gpio_shifter_en;
	ret = devm_gpio_request(dev, ctx->gpio_shifter_en, "shifter_en");
	if (ret)
		return ret;
	ret = gpio_direction_output(ctx->gpio_shifter_en, 0);
	if (ret)
		return ret;

	ctx->ldo_nb.notifier_call = fan_ldo_notify;
	ret = devm_regulator_register_notifier(ctx->ldo, &ctx->ldo_nb);
	if (ret)
		return ret;
	ctx->notifier_live = true;
	ctx->fan_support = true;
	mca_sysfs_init_attrs(fan_sysfs_attrs, fan_sysfs_field_tbl, FAN_PROP_MAX);
	ret = mca_sysfs_create_link_group("hw_monitor", "pwm_fan", dev, &fan_sysfs_attr_group);
	if (ret) {
		fan_stop(pdev);
		return ret;
	}
	ctx->sysfs_live = true;
	mca_log_info("fan interface registered\n");
	return 0;
}

static const struct of_device_id of_pwm_fan_match[] = {
	{ .compatible = "xm,xm-pwm-fan" },
	{ },
};
MODULE_DEVICE_TABLE(of, of_pwm_fan_match);

static struct platform_driver pwm_fan_driver = {
	.probe = fan_probe,
	.remove = fan_remove,
	.shutdown = fan_stop,
	.driver = {
		.name = "pwm-fan",
		.of_match_table = of_pwm_fan_match,
	},
};
module_platform_driver(pwm_fan_driver);

MODULE_AUTHOR("linjiashuo <linjiashuo@xiaomi.com>");
MODULE_ALIAS("platform:pwm-fan");
MODULE_DESCRIPTION("PWM FAN driver");
MODULE_LICENSE("GPL");
