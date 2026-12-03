// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 */
// MIUI ADD: Camera_CameraOpt
#include "cam_mm.h"
#include <trace/hooks/vmscan.h>
#include "cam_msger_common.h"
#include <linux/string_helpers.h>
#include <linux/mmzone.h>
#include <linux/mm.h>
#include <linux/fdtable.h>
#include <linux/pid.h>
#include "cam_pid.h"
#include <linux/fs.h>
#include <linux/file.h>

#define WRITE_ERR_CMD_LIENE_INVALID  -5001
#define WRITE_ERR_FORMAT_INVALID	 -5002
#define WRITE_ERR_KERL_ALLOC_FAILE   -5004
#define WRITE_ERR_WATERMARK_TYPE_INVALID     -5005
#define WRITE_ERR_WATERMARK_DISTANCE_INVALID -5006

// static void sched_dump(void){
// }
void cam_mm_ioctl(struct file *filp, unsigned int cmd,  unsigned long arg, u8 *hit)
{
	if (cmd != IOC_CMD_MM_DUMP)
		return;
    //sched_dump();
	*hit = 1;
}
struct pinned_file {
	struct list_head node;
	struct file *file;
};

/* iterate_fd() holds files->file_lock while this valid descriptor is pinned. */
static int collect_cached_file(const void *data, struct file *file, unsigned int fd)
{
	struct list_head *files = (struct list_head *)data;
	struct pinned_file *pin;

	if (!file->f_mapping || mapping_empty(file->f_mapping))
		return 0;
	pin = kmalloc(sizeof(*pin), GFP_ATOMIC);
	if (!pin)
		return -ENOMEM;
	pin->file = get_file(file);
	list_add_tail(&pin->node, files);
	return 0;
}

void try_to_free_file_cache(int target_pid)
{
	struct task_struct *task;
	struct pinned_file *pin, *next;
	struct pid *pid;
	LIST_HEAD(files);

	if (target_pid <= 0)
		return;
	pid = find_get_pid(target_pid);
	task = get_pid_task(pid, PIDTYPE_PID);
	put_pid(pid);
	if (!task)
		return;
	task_lock(task);
	iterate_fd(task->files, 0, collect_cached_file, &files);
	task_unlock(task);
	put_task_struct(task);

	list_for_each_entry_safe(pin, next, &files, node) {
		invalidate_mapping_pages(pin->file->f_mapping, 0, -1);
		fput(pin->file);
		list_del(&pin->node);
		kfree(pin);
		cond_resched();
	}
}

int cam_mm_rw(struct file *fp, char *buff, int length, u8 *hit)
{
	int  idx = 0;
	int  node = 0;
	int  zoneid = 0;
	int  watermark_type = -1;
	int  watermark_distance = -1;
	char *rest	= buff;
	char *token   = NULL;
	struct zone *zone;
	unsigned long flags;
	pg_data_t *pgdat = NULL;

	if (buff == NULL || length <= 3)
		return WRITE_ERR_CMD_LIENE_INVALID;

	*hit = 0;
	if (!(msger_siwtches & MM_ENABLE))
		return -1;

	if (strncmp(buff, "mm", 2) == 0)
		*hit = 1;

	if (!(*hit))
		return -1;

	if (strstr(buff, SPLIT_DELIM) == NULL)
		return WRITE_ERR_FORMAT_INVALID;

	m_pr(LTYPE_MM, "[%s] buff:%s len:%d\n", __func__, buff, length);

	while ((token = strsep(&rest, SPLIT_DELIM)) != NULL) {
		if (idx > 2)
			break;

		if (idx == 1) {
			if (kstrtoint(token, 10, &watermark_type))
				return WRITE_ERR_WATERMARK_TYPE_INVALID;
			if (watermark_type < WATHERMARK_TYPE_MIN || watermark_type > MEMORY_OPERATION_TYPE_DROP_FILE_CACHE)
				return WRITE_ERR_WATERMARK_TYPE_INVALID;

			m_pr(LTYPE_MM, " %s watermark_type:%d.\n", __func__, watermark_type);
		}
		if (idx == 2) {
			if (kstrtoint(token, 10, &watermark_distance))
				return WRITE_ERR_WATERMARK_TYPE_INVALID;
			if (watermark_distance < 0)
				return WRITE_ERR_WATERMARK_TYPE_INVALID;

			m_pr(LTYPE_MM, " %s watermark_distance:%d.\n", __func__, watermark_distance);
		}
		idx++;
	}

	if(watermark_type == MEMORY_OPERATION_TYPE_DROP_FILE_CACHE) {
		try_to_free_file_cache(watermark_distance);
	} else {
		for_each_online_node(node) {
			pgdat = NODE_DATA(node);
			for (zoneid = 0; zoneid < MAX_NR_ZONES; zoneid++) {
				zone = &pgdat->node_zones[zoneid];
				spin_lock_irqsave(&zone->lock, flags);
				if (watermark_type == WATHERMARK_TYPE_MIN)
					zone->_watermark[WMARK_MIN]   = min_wmark_pages(zone) + watermark_distance;

				if (watermark_type == WATHERMARK_TYPE_LOW)
					zone->_watermark[WMARK_LOW]   = low_wmark_pages(zone) + watermark_distance;

				if (watermark_type == WATHERMARK_TYPE_HIGH)
					zone->_watermark[WMARK_HIGH]  = high_wmark_pages(zone) + watermark_distance;

				spin_unlock_irqrestore(&zone->lock, flags);
			}
		}
	}

	return length;
}

//static void xmi_vh_tune_swappiness(void *unused, int *swappiness)
//{
//	m_pr(LTYPE_MM, " %s swappiness:%d.\n", __func__, *swappiness);
//}
//static void xmi_rvh_set_balance_anon_file_reclaim(void *unused, bool *balance_anon_file_reclaim)
//{
//	m_pr(LTYPE_MM, " %s balance_anon_file_reclaim:%d.\n", __func__, *balance_anon_file_reclaim);
//}
//static void xmi_trace_android_vh_tune_scan_type(void *unused, enum scan_balance *scan_type)
//{
//}
void cam_mm_init(void)
{
	m_pr(LTYPE_MM, " %s finish.\n", __func__);
	//register_trace_android_vh_tune_swappiness(xmi_vh_tune_swappiness, NULL);
	//register_trace_android_rvh_set_balance_anon_file_reclaim(xmi_rvh_set_balance_anon_file_reclaim, NULL);
	//register_trace_android_vh_tune_scan_type(xmi_trace_android_vh_tune_scan_type, NULL);
}
// END Camera_CameraOpt
