// SPDX-License-Identifier: GPL-2.0-only
/* Annibale variant of MiCode's X801 selector. No asynchronous init task. */
#include <linux/module.h>
#include <linux/of.h>
#include "x801/rsmc_start_x801.h"

static bool enable_x801;
module_param(enable_x801, bool, 0400);
MODULE_PARM_DESC(enable_x801, "Opt in to the X801 variant on a matching development board");

static int __init rsmc_init(void)
{
	struct device_node *np;

	if (!enable_x801)
		return -ENODEV;
	for_each_compatible_node(np, NULL, "xiaomi_rsmc") {
		if (!of_device_is_available(np) ||
		    !of_property_read_bool(np, "rsmc_enable_x801"))
			continue;
		of_node_put(np);
		return rsmc_start_x801();
	}
	return -ENODEV;
}

static void __exit rsmc_exit(void)
{
	rsmc_stop_x801();
}

module_init(rsmc_init);
module_exit(rsmc_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("X801 RSMC development variant");
