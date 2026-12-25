// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (C) 2020-2022 Oplus. All rights reserved.
 * Adapted from MiCode dijun-v-oss for the annibale cpuset policy.
 */
#include <linux/bitmap.h>
#include <linux/cgroup.h>
#include <linux/cred.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/pagemap.h>
#include <linux/sched/rt.h>
#include <linux/vmstat.h>
#include <trace/hooks/mm.h>

#include "memory_policy.h"

static unsigned long high_wm;
static bool enable = true;
static bool ra_close_large_folio_enable = true;
static DECLARE_BITMAP(disabled_apps, TRACKED_APPS);

static bool background_readahead(void)
{
	char path[128];
	struct cgroup_subsys_state *css;
	int len;

	if (!READ_ONCE(enable) || rt_task(current) ||
	    global_zone_page_state(NR_FREE_PAGES) >= high_wm)
		return false;
	/* kernfs_path() takes the rename lock. A raw kn->name can be freed. */
	rcu_read_lock();
	css = task_css(current, cpuset_cgrp_id);
	len = css ? cgroup_path(css->cgroup, path, sizeof(path)) : 0;
	rcu_read_unlock();

	return len > 0 && len < sizeof(path) && !strcmp(kbasename(path), "background");
}

static void adjust_readaround(void *data, unsigned int ra_pages, pgoff_t pgoff,
			      pgoff_t *start, unsigned int *size, unsigned int *async_size)
{
	unsigned int pages = ra_pages / 2;

	if (pages && background_readahead()) {
		*start = readaround_start(pgoff, pages);
		*size = pages;
		*async_size = pages / 4;
	}
}

static void adjust_readahead(void *data, struct readahead_control *ractl,
			     unsigned long *max_pages)
{
	unsigned long pages;

	if (!ractl || !ractl->ra || !max_pages)
		return;
	pages = ractl->ra->ra_pages / 2;

	if (pages && background_readahead())
		*max_pages = min(*max_pages, pages);
}

static void limit_erofs_folios(void *data, struct readahead_control *ractl,
			       struct file_ra_state *ra, int order, gfp_t *gfp,
			       bool *bypass)
{
	if (READ_ONCE(ra_close_large_folio_enable) && bypass && ractl && ractl->mapping &&
	    ractl->mapping->host && ractl->mapping->host->i_sb &&
	    ractl->mapping->host->i_sb->s_magic == EROFS_SUPER_MAGIC_V1)
		*bypass = true;
}

static void should_fault_around(void *data, struct vm_fault *vmf, bool *around)
{
	unsigned int index = app_index(__kuid_val(current_uid()));

	if (index < TRACKED_APPS && test_bit(index, disabled_apps))
		*around = false;
}

/* module_param_cb serializes writers. Keep readers lockless on the fault path. */
static int fault_around_set(const char *value, const struct kernel_param *kp)
{
	unsigned int uid, index;
	int ret = kstrtouint(value, 10, &uid);

	if (ret)
		return ret;
	if (!uid) {
		for (index = 0; index < TRACKED_APPS; index++)
			clear_bit(index, disabled_apps);
		return 0;
	}
	index = app_index(uid);
	if (index >= TRACKED_APPS)
		return -EINVAL;
	set_bit(index, disabled_apps);
	return 0;
}

static int fault_around_get(char *buf, const struct kernel_param *kp)
{
	unsigned int index;
	int pos = 0;

	for_each_set_bit(index, disabled_apps, TRACKED_APPS)
		pos += scnprintf(buf + pos, PAGE_SIZE - pos, "%u\n", FIRST_APP_UID + index);
	return pos;
}

static const struct kernel_param_ops fault_around_ops = {
	.set = fault_around_set,
	.get = fault_around_get,
};

static int __init dynamic_readahead_init(void)
{
	pg_data_t *pgdat = NODE_DATA(numa_node_id());
	int i, ret;

	for (i = 0; i < MAX_NR_ZONES; i++)
		high_wm += high_wmark_pages((&pgdat->node_zones[i]));
	ret = register_trace_android_vh_ra_tuning_max_page(adjust_readahead, NULL);
	if (ret)
		return ret;
	ret = register_trace_android_vh_tune_mmap_readaround(adjust_readaround, NULL);
	if (ret)
		goto remove_ra;
	ret = register_trace_android_vh_page_cache_ra_order_bypass(limit_erofs_folios, NULL);
	if (ret)
		goto remove_readaround;
	ret = register_trace_android_vh_should_fault_around(should_fault_around, NULL);
	if (!ret)
		return 0;
	unregister_trace_android_vh_page_cache_ra_order_bypass(limit_erofs_folios, NULL);
remove_readaround:
	unregister_trace_android_vh_tune_mmap_readaround(adjust_readaround, NULL);
remove_ra:
	unregister_trace_android_vh_ra_tuning_max_page(adjust_readahead, NULL);
	tracepoint_synchronize_unregister();
	return ret;
}

static void __exit dynamic_readahead_exit(void)
{
	unregister_trace_android_vh_should_fault_around(should_fault_around, NULL);
	unregister_trace_android_vh_page_cache_ra_order_bypass(limit_erofs_folios, NULL);
	unregister_trace_android_vh_tune_mmap_readaround(adjust_readaround, NULL);
	unregister_trace_android_vh_ra_tuning_max_page(adjust_readahead, NULL);
	tracepoint_synchronize_unregister();
}

module_init(dynamic_readahead_init);
module_exit(dynamic_readahead_exit);
module_param(enable, bool, 0600);
MODULE_PARM_DESC(enable, "Reduce background readahead under memory pressure");
module_param(ra_close_large_folio_enable, bool, 0600);
MODULE_PARM_DESC(ra_close_large_folio_enable, "Disable large folio readahead on EROFS");
module_param_cb(fault_around, &fault_around_ops, NULL, 0660);
MODULE_PARM_DESC(fault_around, "Write app UID to disable fault-around, 0 to clear (app IDs 10000-10511)");
MODULE_LICENSE("GPL v2");
