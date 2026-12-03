// SPDX-License-Identifier: GPL-2.0-only
/* Copyright (c) 2018-2021, The Linux Foundation. All rights reserved.
 * Copyright (c) 2024, Xiaomi Corporation, Inc. All rights reserved.
 */
#include <linux/device.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/notifier.h>
#include <linux/usb/ucsi_glink.h>
#include <sound/core.h>
#include <sound/jack.h>
#include <sound/soc.h>
#include "typec_analog_acc.h"

/* Xiaomi userspace uses VIDEOOUT to indicate an unsupported analog headset. */
#define JACK_TYPEC_ANALOG_MASK (SND_JACK_VIDEOOUT | SND_JACK_HEADSET)

struct typec_analog_acc {
	struct snd_soc_component *component;
	struct snd_soc_jack jack;
	struct notifier_block notifier;
	struct mutex lock;
	bool attached;
};

static int accessory_event(struct notifier_block *nb, unsigned long event,
			   void *data)
{
	struct typec_analog_acc *acc = container_of(nb, struct typec_analog_acc,
						  notifier);
	const struct ucsi_glink_constat_info *info = data;
	bool attached;

	if (!info || (info->acc != TYPEC_ACCESSORY_AUDIO &&
		      info->acc != TYPEC_ACCESSORY_NONE))
		return NOTIFY_DONE;
	attached = info->acc == TYPEC_ACCESSORY_AUDIO;
	mutex_lock(&acc->lock);
	if (acc->attached != attached) {
		acc->attached = attached;
		snd_soc_jack_report(&acc->jack, attached ? JACK_TYPEC_ANALOG_MASK : 0,
				    JACK_TYPEC_ANALOG_MASK);
	}
	mutex_unlock(&acc->lock);
	return NOTIFY_DONE;
}

static void accessory_release(struct device *dev, void *res)
{
	struct typec_analog_acc *acc = res;

	unregister_ucsi_glink_notifier(&acc->notifier);
}

static int accessory_matches(struct device *dev, void *res, void *component)
{
	struct typec_analog_acc *acc = res;

	return acc->component == component;
}

/* ASoC serializes component probe and remove for this card. */
int typec_analog_acc_init(struct snd_soc_component *component)
{
	struct typec_analog_acc *acc;
	int ret;

	if (!component || !component->dev || !component->card ||
	    !component->card->snd_card)
		return -EINVAL;
	if (devres_find(component->dev, accessory_release, accessory_matches, component))
		return 0;
	acc = devres_alloc(accessory_release, sizeof(*acc), GFP_KERNEL);
	if (!acc)
		return -ENOMEM;
	acc->component = component;
	acc->notifier.notifier_call = accessory_event;
	mutex_init(&acc->lock);
	ret = snd_soc_card_jack_new(component->card, "Typec_analog Jack",
				    JACK_TYPEC_ANALOG_MASK, &acc->jack);
	if (ret)
		goto free_acc;
	ret = register_ucsi_glink_notifier(&acc->notifier);
	if (ret) {
		snd_device_free(component->card->snd_card, acc->jack.jack);
		goto free_acc;
	}
	devres_add(component->dev, acc);
	return 0;

free_acc:
	devres_free(acc);
	return ret;
}
EXPORT_SYMBOL(typec_analog_acc_init);

void typec_analog_acc_exit(struct snd_soc_component *component)
{
	devres_release(component->dev, accessory_release, accessory_matches, component);
}
EXPORT_SYMBOL_GPL(typec_analog_acc_exit);

MODULE_DESCRIPTION("Xiaomi USB Type-C analog accessory jack notification");
MODULE_LICENSE("GPL v2");
