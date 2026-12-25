// SPDX-License-Identifier: GPL-2.0-only
/* Host-only virtual sysfs and responses. Do not interact with real PM or firmware. */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef unsigned long long u64;
typedef uint8_t u8;
typedef long long ktime_t;
#define __init
#define __exit
#define PAGE_SIZE 4096
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define EXPORT_SYMBOL(x)
#define module_init(x)
#define module_exit(x)
#define MODULE_DESCRIPTION(x)
#define MODULE_LICENSE(x)
#define IS_ERR(x) ((uintptr_t)(x) >= (uintptr_t)-4095)
#define PTR_ERR(x) ((intptr_t)(x))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, y) ((x) = (y))
#define PM_SUSPEND_PREPARE 1
#define PM_POST_SUSPEND 2
#define NOTIFY_OK 1
#define ktime_get_boottime() now
#define ktime_ms_delta(x, y) ((x) - (y))
#define pr_info(fmt, v) do { ++messages; elapsed = (v); } while (0)
#define QCOM_STATS_CX_VOTES 29
#define QCOM_STATS_DDR_VOTES 28
#define NUM_MAX_SCID 64
struct qcom_sleep_snapshot {
	uint32_t stat_type, count;
	u64 last_entered_at, last_exited_at, accumulated;
};
struct qcom_stats_cx_vote_info { u8 level; };
struct ddr_stats_ss_vote_info { uint32_t ab, ib; };
struct llc_island_stats_active_scids { u64 scid_count[64], cur_scid_status; };
struct notifier_block { int (*notifier_call)(struct notifier_block *, unsigned long, void *); };
struct class { int active; };
struct device { int active; };
struct attribute { const char *name; int mode; };
struct attribute_group { const char *name; struct attribute **attrs; };
struct class_attribute {
	const char *name;
	ssize_t (*show)(const struct class *, const struct class_attribute *, char *);
	ssize_t (*store)(const struct class *, const struct class_attribute *, const char *, size_t);
};
struct device_attribute {
	struct attribute attr;
	ssize_t (*show)(struct device *, struct device_attribute *, char *);
	void *store;
};
#define CLASS_ATTR_RO(x) struct class_attribute class_attr_##x = { #x, x##_show, NULL }
#define CLASS_ATTR_RW(x) struct class_attribute class_attr_##x = { #x, x##_show, x##_store }
#define __ATTR(x, m, show, store) { { #x, m }, show, store }
static struct class cls;
static struct device dev;
static struct notifier_block *pm;
static const struct class_attribute *files[8];
static int step, fail, nr, queries, sleep_error, vote_error, messages;
static ktime_t elapsed, now;
static bool partial;
static char page[PAGE_SIZE];

static int register_pm_notifier(struct notifier_block *nb)
{
	assert(!pm);
	if (++step == fail)
		return -ENOMEM;
	pm = nb;
	return 0;
}

static void unregister_pm_notifier(struct notifier_block *nb)
{
	assert(pm && pm == nb);
	pm = NULL;
}

static struct class *class_create(const char *name)
{
	assert(!cls.active && !strcmp(name, "power_debug"));
	if (++step == fail)
		return (void *)-ENOMEM;
	cls.active = 1;
	return &cls;
}

static int class_create_file(struct class *c, const struct class_attribute *attr)
{
	assert(c == &cls && c->active && nr < 8 && attr->show);
	if (++step == fail)
		return -ENOMEM;
	files[nr++] = attr;
	return 0;
}

static void class_remove_file(struct class *c, const struct class_attribute *attr)
{
	assert(!dev.active && c->active && nr > 0 && files[nr - 1] == attr);
	files[--nr] = NULL;
}

static void class_destroy(struct class *c)
{
	assert(c == &cls && c->active && !nr && !dev.active);
	c->active = 0;
}

static struct device *device_create_with_groups(const struct class *c, void *parent,
		int major, void *data, const struct attribute_group **groups, const char *name)
{
	assert(c == &cls && c->active && nr == 8 && !dev.active);
	assert(!strcmp(name, "mi_power_device") && !groups[1]);
	assert(!strcmp(groups[0]->name, "qcom_sleep_stats") && !groups[0]->attrs[10]);
	if (++step == fail)
		return (void *)-ENOMEM;
	dev.active = 1;
	return &dev;
}

static void device_unregister(struct device *d)
{
	assert(d == &dev && dev.active && nr == 8);
	dev.active = 0;
}

static int sysfs_emit_at(char *buf, int off, const char *fmt, ...)
{
	int n;
	va_list args;

	assert(buf == page && off >= 0 && off < PAGE_SIZE);
	va_start(args, fmt);
	n = vsnprintf(buf + off, PAGE_SIZE - off, fmt, args);
	va_end(args);
	assert(n >= 0 && n < PAGE_SIZE - off);
	return n;
}
#define sysfs_emit(buf, ...) sysfs_emit_at(buf, 0, __VA_ARGS__)

static int kstrtouint(const char *buf, int base, unsigned int *out)
{
	char *end;
	unsigned long value = strtoul(buf, &end, base);

	if (*buf == '-' || end == buf || (*end && strcmp(end, "\n")))
		return -EINVAL;
	if (value > UINT_MAX)
		return -ERANGE;
	*out = value;
	return 0;
}

static int kstrtou8(const char *buf, int base, u8 *out)
{
	unsigned int value;
	int ret = kstrtouint(buf, base, &value);

	if (ret || value > UINT8_MAX)
		return ret ? ret : -ERANGE;
	*out = value;
	return 0;
}

struct wakeup_source { int lock; bool active; const char *name; };
static char too_long[PAGE_SIZE];
static struct wakeup_source wake[] = {
	{ 0, false, "idle" }, { 0, true, "charging" }, { 0, true, NULL },
	{ 0, true, "radio" }, { 0, true, too_long },
};
static int protected;
#define for_each_wakeup_source(w) for (w = wake; w < wake + ARRAY_SIZE(wake); ++w)
#define spin_lock_irqsave(l, fl) do { assert(protected && !*(l)); *(l) = 1; fl = 1; } while (0)
#define spin_unlock_irqrestore(l, fl) do { assert((fl) && *(l)); *(l) = 0; } while (0)
static int wakeup_sources_read_lock(void)
{
	assert(!protected);
	return protected = 1;
}

static void wakeup_sources_read_unlock(int id)
{
	assert(protected && id == protected);
	protected = 0;
}

static int qcom_stats_read_sleep(const char *name, struct qcom_sleep_snapshot *data)
{
	++queries;
	if (sleep_error)
		return sleep_error;
	if (partial && strcmp(name, "modem"))
		return -ENOENT;
	memcpy(&data->stat_type, "TEST", 4);
	data->count = UINT32_MAX;
	data->last_entered_at = data->last_exited_at = data->accumulated = UINT64_MAX;
	return 0;
}

static int cx_stats_get_ss_vote_info(int n, struct qcom_stats_cx_vote_info *data)
{
	++queries;
	assert(n == 29);
	if (vote_error)
		return vote_error;
	memset(data, 255, n * sizeof(*data));
	return 0;
}

static int ddr_stats_get_ss_vote_info(int n, struct ddr_stats_ss_vote_info *data)
{
	++queries;
	assert(n == 28);
	if (vote_error)
		return vote_error;
	for (int i = 0; i < n; ++i)
		data[i].ab = data[i].ib = 16383;
	return 0;
}

static int llc_stats_get_active_scids(struct llc_island_stats_active_scids *data)
{
	++queries;
	if (vote_error)
		return vote_error;
	memset(data, 255, sizeof(*data));
	return 0;
}

/* PRODUCTION */

static void check_controls(void)
{
	assert(mi_power_mode() == 0);
	assert(power_mode_store(NULL, NULL, "4\n", 2) == 2 && mi_power_mode() == 4);
	assert(power_mode_store(NULL, NULL, "5", 1) == -ERANGE);
	assert(power_mode_store(NULL, NULL, "3\0x", 3) == -EINVAL);
	assert(power_mode_store(NULL, NULL, "x", 1) == -EINVAL);
	assert(power_mode_store(NULL, NULL, "256", 3) == -ERANGE);
	assert(power_mode_show(NULL, NULL, page) == 2 && !strcmp(page, "4\n"));
	assert(temp_aware_show(NULL, NULL, page) == 3 && !strcmp(page, "10\n"));
	assert(temp_aware_store(NULL, NULL, "9", 1) == 1);
	assert(temp_aware_store(NULL, NULL, "10", 2) == -ERANGE);
	assert(temp_aware_show(NULL, NULL, page) == 2 && !strcmp(page, "9\n"));
	assert(debug_suspend_store(NULL, NULL, "0x80", 4) == -EOPNOTSUPP);
	assert(debug_suspend_store(NULL, NULL, "1\0x", 3) == -EINVAL);
	pm->notifier_call(pm, PM_SUSPEND_PREPARE, NULL);
	pm->notifier_call(pm, PM_POST_SUSPEND, NULL);
	assert(!messages);
	assert(debug_suspend_store(NULL, NULL, "1", 1) == 1);
	now = 100;
	pm->notifier_call(pm, PM_SUSPEND_PREPARE, NULL);
	now = 130;
	pm->notifier_call(pm, PM_POST_SUSPEND, NULL);
	pm->notifier_call(pm, PM_POST_SUSPEND, NULL);
	assert(messages == 1 && elapsed == 30);
	memset(too_long, 'x', sizeof(too_long));
	assert(wakeup_device_list_show(NULL, NULL, page) > 0);
	assert(!strcmp(page, "charging radio \n") && !protected && !queries);
}

static void check_stats(void)
{
	static const char * const names[] = {
		"apss", "modem", "adsp", "adsp_island", "cdsp", "slpi",
		"slpi_island", "aosd", "cxsd", "ddr",
	};

	assert(subsystem_sleep_state_show(NULL, NULL, page) > 0 && queries == 13);
	assert(strstr(page, "wpss:TEST") && strstr(page, "gpu:TEST") && strstr(page, "display:TEST"));
	for (int i = 0; i < 10; i++) {
		assert(sleep_entries[i]->mode == 0444 && !sleep_attrs[i].store);
		assert(!strcmp(sleep_entries[i]->name, names[i]));
		assert(strstr(page, names[i]));
	}
	for (int i = 0; i < 10; i++) {
		assert(sleep_attrs[i].show(&dev, &sleep_attrs[i], page) > 0);
		assert(!strncmp(page, names[i], strlen(names[i])));
		assert(strstr(page, "Accumulated Duration = 18446744073709551615"));
	}
	partial = true;
	assert(subsystem_sleep_state_show(NULL, NULL, page) > 0);
	assert(!strncmp(page, "modem:TEST", 10) && !strstr(page, "apss"));
	sleep_error = -ENODEV;
	assert(subsystem_sleep_state_show(NULL, NULL, page) == -ENODATA);
	assert(sleep_stat_show(&dev, &sleep_attrs[0], page) == -ENODEV);
	sleep_error = -EIO;
	assert(subsystem_sleep_state_show(NULL, NULL, page) == -EIO);
	vote_error = -ETIMEDOUT;
	assert(cxvt_state_show(NULL, NULL, page) == -ETIMEDOUT);
	assert(ddrvt_state_show(NULL, NULL, page) == -ETIMEDOUT);
	assert(llcvt_state_show(NULL, NULL, page) == -ETIMEDOUT);
	vote_error = 0;
	assert(cxvt_state_show(NULL, NULL, page) > 0 && strstr(page, "28, vote: 255"));
	assert(ddrvt_state_show(NULL, NULL, page) > 0 && strstr(page, "27 avg: 16383 peak: 16383"));
	assert(llcvt_state_show(NULL, NULL, page) > 0);
	assert(strstr(page, "63, vote: 0xffffffffffffffff") && strstr(page, "status: 0xffffffffffffffff"));
}

int main(void)
{
	for (fail = 1; fail <= 11; fail++) {
		step = 0;
		assert(mi_power_init() == -ENOMEM && step == fail);
		assert(!pm && !cls.active && !dev.active && !nr && !queries);
	}
	step = fail = 0;
	assert(!mi_power_init() && pm && nr == 8 && dev.active && !queries);
	check_controls();
	check_stats();
	mi_power_exit();
	assert(!pm && !cls.active && !dev.active && !nr);
	return 0;
}
