// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#define SND_JACK_VIDEOOUT 16
#define SND_JACK_HEADSET 3
#define NOTIFY_DONE 0
#define GFP_KERNEL 0
#define EXPORT_SYMBOL(s)
#define EXPORT_SYMBOL_GPL(s)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))

struct device { void *res; };
struct snd_soc_card { void *snd_card; };
struct snd_soc_component { struct device *dev; struct snd_soc_card *card; };
struct snd_soc_jack { void *jack; };
struct notifier_block {
	int (*notifier_call)(struct notifier_block *, unsigned long, void *);
};
enum { TYPEC_ACCESSORY_NONE, TYPEC_ACCESSORY_AUDIO, TYPEC_ACCESSORY_DEBUG };
struct ucsi_glink_constat_info { int acc; };
struct mutex { int held; };
static void mutex_init(struct mutex *m) { m->held = 0; }
static void mutex_lock(struct mutex *m) { assert(!m->held); m->held = 1; }
static void mutex_unlock(struct mutex *m) { assert(m->held); m->held = 0; }

typedef void (*release_fn)(struct device *, void *);
typedef int (*match_fn)(struct device *, void *, void *);
static int fail_alloc, jack_error, register_error, allocations, jacks, reports;
static int last_report, unregistered;
static struct notifier_block *active;
static int send_event(struct notifier_block *nb, int type)
{
	struct ucsi_glink_constat_info info = { type };
	return nb->notifier_call(nb, 0, &info);
}
static void *devres_find(struct device *d, release_fn f, match_fn match, void *key)
{
	return d->res && match(d, d->res, key) ? d->res : NULL;
}
static void *devres_alloc(release_fn f, size_t size, int flags)
{
	if (fail_alloc)
		return NULL;
	allocations++;
	return calloc(1, size);
}
static void devres_free(void *p) { assert(allocations); allocations--; free(p); }
static void devres_add(struct device *d, void *p) { assert(!d->res); d->res = p; }
static int devres_release(struct device *d, release_fn f, match_fn match, void *key)
{
	void *p = devres_find(d, f, match, key);
	if (!p)
		return -ENOENT;
	d->res = NULL;
	f(d, p);
	devres_free(p);
	return 0;
}
static int snd_soc_card_jack_new(struct snd_soc_card *card, const char *name,
				int mask, struct snd_soc_jack *jack)
{
	assert(!strcmp(name, "Typec_analog Jack") && mask == 0x13);
	if (jack_error)
		return jack_error;
	jacks++;
	jack->jack = card->snd_card;
	return 0;
}
static void snd_device_free(void *card, void *jack)
{
	assert(card == jack && jacks > 0);
	jacks--;
}
static void snd_soc_jack_report(struct snd_soc_jack *jack, int status, int mask)
{
	assert(jack->jack && mask == 0x13);
	reports++;
	last_report = status;
}
static int register_ucsi_glink_notifier(struct notifier_block *nb)
{
	if (register_error)
		return register_error;
	assert(!active);
	active = nb;
	send_event(nb, TYPEC_ACCESSORY_AUDIO);
	return 0;
}
static int unregister_ucsi_glink_notifier(struct notifier_block *nb)
{
	assert(nb == active && allocations);
	active = NULL;
	unregistered++;
	return 0;
}
#include "typec_analog_acc.c"

int main(void)
{
	struct device dev = { 0 };
	struct snd_soc_card card = { .snd_card = &dev };
	struct snd_soc_component component = { &dev, &card };

	assert(typec_analog_acc_init(NULL) == -EINVAL);
	fail_alloc = 1;
	assert(typec_analog_acc_init(&component) == -ENOMEM);
	fail_alloc = 0;
	jack_error = -EINVAL;
	assert(typec_analog_acc_init(&component) == -EINVAL);
	jack_error = 0;
	register_error = -EAGAIN;
	assert(typec_analog_acc_init(&component) == -EAGAIN);
	assert(!active && !dev.res && !allocations && !jacks);
	register_error = 0;
	assert(!typec_analog_acc_init(&component) && active && jacks == 1);
	assert(!typec_analog_acc_init(&component) && allocations == 1 && jacks == 1);
	assert(reports == 1 && last_report == 0x13);
	active->notifier_call(active, 0, NULL);
	send_event(active, TYPEC_ACCESSORY_DEBUG);
	send_event(active, TYPEC_ACCESSORY_AUDIO);
	assert(reports == 1);
	send_event(active, TYPEC_ACCESSORY_NONE);
	send_event(active, TYPEC_ACCESSORY_NONE);
	assert(reports == 2 && last_report == 0);
	typec_analog_acc_exit(&component);
	typec_analog_acc_exit(&component);
	assert(!dev.res && !active && !allocations && unregistered == 1);
	/* The card frees its ALSA jack after component removal. */
	snd_device_free(card.snd_card, card.snd_card);
	assert(!typec_analog_acc_init(&component));
	typec_analog_acc_exit(&component);
	assert(unregistered == 2);
	return 0;
}
