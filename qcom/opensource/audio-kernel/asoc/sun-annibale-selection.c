// SPDX-License-Identifier: GPL-2.0-only
#include <linux/device.h>
#include <linux/export.h>
#include <linux/of.h>
#include <asoc/annibale-smartpa.h>
#include "sun-annibale-family.h"

/* Select the codec pair before an alternative driver touches reset or I2C. */
bool annibale_smartpa_selected(struct device *dev)
{
	struct device_node *card, *first = NULL;
	struct of_phandle_args args;
	const char *family;
	int i;

	if (!dev || !dev->of_node)
		return false;
	family = annibale_smartpa_family(dev->of_node);
	if (!family)
		return false;
	for_each_compatible_node(card, NULL, "qcom,sun-asoc-snd") {
		bool match = false;

		if (!of_device_is_available(card) ||
		    of_count_phandle_with_args(card, "xiaomi,smartpa-codecs", "#sound-dai-cells") != 2)
			continue;
		for (i = 0; i < 2; i++) {
			const char *other;

			if (of_parse_phandle_with_args(card, "xiaomi,smartpa-codecs",
						       "#sound-dai-cells", i, &args))
				break;
			other = annibale_smartpa_family(args.np);
			if (args.args_count || !other || strcmp(family, other) || args.np == first ||
			    !of_device_is_available(args.np) ||
			    !of_property_read_bool(args.np, "xiaomi,annibale-audio")) {
				of_node_put(args.np);
				break;
			}
			match |= args.np == dev->of_node;
			if (!i)
				first = args.np;
			else
				of_node_put(args.np);
		}
		of_node_put(first);
		first = NULL;
		if (i == 2 && match) {
			of_node_put(card);
			return true;
		}
	}
	return false;
}
EXPORT_SYMBOL_GPL(annibale_smartpa_selected);
