/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef __SUN_ANNIBALE_FAMILY_H
#define __SUN_ANNIBALE_FAMILY_H

#include <linux/of.h>

static inline const char *annibale_smartpa_family(struct device_node *node)
{
	if (of_device_is_compatible(node, "tfa,tfa98xx"))
		return "tfa98xx";
	if (of_device_is_compatible(node, "si,sia91xx-i2c"))
		return "sia91xx";
	if (of_device_is_compatible(node, "awinic,aw882xx_smartpa"))
		return "aw882xx";
	if (of_device_is_compatible(node, "foursemi,fs16xx"))
		return "fs19xx";
	return NULL;
}

#endif
