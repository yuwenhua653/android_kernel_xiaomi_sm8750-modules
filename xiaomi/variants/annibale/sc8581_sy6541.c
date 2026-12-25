// SPDX-License-Identifier: GPL-2.0-only
/*
 * Annibale master identification and configuration readback only.
 * Never register a second I2C driver, instantiate a client, alter GPIOs,
 * enable charging, clear fault latches, or attempt protection setup.
 */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/pm_runtime.h>
#include "pump_read.h"

static bool enable_query;
module_param(enable_query, bool, 0400);
MODULE_PARM_DESC(enable_query, "Allow explicit read-only master queries in a development build");

static int read_config(void *data, unsigned char reg)
{
	return i2c_smbus_read_byte_data(data, reg);
}

static int master_snapshot(struct i2c_client *client, struct pump_snapshot *out)
{
	struct device *dev = &client->dev;
	int ret = -EBUSY;

	if (!device_trylock(dev))
		return ret;
	if (!device_is_registered(dev) || client->addr != 0x6e ||
	    (client->flags & I2C_CLIENT_TEN) ||
	    (dev->driver && strcmp(dev->driver->name, "sc8581_charger_pump"))) {
		ret = -ENODEV;
		goto unlock;
	}
	if (pm_runtime_suspended(dev) || dev->power.is_suspended)
		goto unlock;
	if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_READ_BYTE_DATA)) {
		ret = -EOPNOTSUPP;
		goto unlock;
	}
	ret = pump_snapshot_read(client, read_config, out);
unlock:
	device_unlock(dev);
	return ret;
}

static int master_get(char *buf, const struct kernel_param *kp)
{
	struct device_node *np;
	struct i2c_client *client;
	struct pump_snapshot s;
	u32 addr, role;
	int ret;

	if (!enable_query)
		return -EACCES;
	for_each_compatible_node(np, NULL, "sc8585_master") {
		if (!of_device_is_available(np) ||
		    of_property_read_u32(np, "reg", &addr) || addr != 0x6e ||
		    of_property_read_u32(np, "ic_role", &role) || role)
			continue;
		client = of_find_i2c_device_by_node(np);
		of_node_put(np);
		if (!client)
			return -ENODEV;
		ret = master_snapshot(client, &s);
		put_device(&client->dev);
		if (ret)
			return ret;
		return scnprintf(buf, PAGE_SIZE, "chip=%s enable_bit=%u mode=%u sync=%s\n",
				 s.chip, s.charge_enabled, s.mode,
				 s.sync_enabled < 0 ? "n/a" : (s.sync_enabled ? "1" : "0"));
	}
	return -ENODEV;
}

static const struct kernel_param_ops master_ops = { .get = master_get };
module_param_cb(master, &master_ops, NULL, 0400);

static int __init pump_diag_init(void)
{
	return enable_query ? 0 : -ENODEV;
}
module_init(pump_diag_init);

static void __exit pump_diag_exit(void)
{
	/* No clients, driver registrations or persistent references. */
}
module_exit(pump_diag_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Partial SC8585/SY6541 read-only identification and mode diagnostic");
