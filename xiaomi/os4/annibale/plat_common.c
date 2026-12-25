// SPDX-License-Identifier: GPL-2.0-only
/* Bounded side table shared by the OSS scheduler clients. No OEM slots. */
#include <linux/hashtable.h>
#include <linux/sched/signal.h>
#include <trace/hooks/sched.h>
#include "os4.h"

static unsigned int sched_relaxed;
static unsigned int critical_rt_prio = 96;
module_param(sched_relaxed, uint, 0644);
module_param(critical_rt_prio, uint, 0644);

struct task_record {
	struct hlist_node link;
	unsigned long identity;
	struct os4_tag tag;
};
static struct task_record records[OS4_TAGS];
static DEFINE_HASHTABLE(by_task, 8);
static HLIST_HEAD(unused_records);
static unsigned int available;
static DEFINE_RAW_SPINLOCK(tag_lock);

struct task_struct *os4_get_task(pid_t pid)
{
	struct task_struct *p;

	if (pid <= 0)
		return NULL;
	rcu_read_lock();
	p = find_task_by_vpid(pid);
	if (p)
		get_task_struct(p);
	rcu_read_unlock();
	return p;
}
EXPORT_SYMBOL_GPL(os4_get_task);

/* De-threading can change PID and start time. Identity stays valid until
 * android_vh_free_task removes this entry, before any address reuse.
 */
static struct task_record *lookup(struct task_struct *p)
{
	struct task_record *row;

	hash_for_each_possible(by_task, row, link, (unsigned long)p)
		if (row->identity == (unsigned long)p)
			return row;
	return NULL;
}

static void release_record(struct task_record *row)
{
	hash_del(&row->link);
	*row = (struct task_record){};
	hlist_add_head(&row->link, &unused_records);
	available++;
}

static void forget_task(void *unused, struct task_struct *p)
{
	unsigned long flags;
	struct task_record *row;

	raw_spin_lock_irqsave(&tag_lock, flags);
	row = lookup(p);
	if (row)
		release_record(row);
	raw_spin_unlock_irqrestore(&tag_lock, flags);
}

unsigned int os4_read(struct task_struct *task, enum os4_field field)
{
	unsigned long flags;
	struct task_record *row;
	unsigned int value = 0;

	if (!task || (unsigned int)field >= NR_FIELDS)
		return 0;
	raw_spin_lock_irqsave(&tag_lock, flags);
	row = lookup(task);
	if (row)
		value = row->tag.value[field];
	raw_spin_unlock_irqrestore(&tag_lock, flags);
	return value;
}
EXPORT_SYMBOL_GPL(os4_read);

int os4_update(struct task_struct **tasks, unsigned int nr,
	       enum os4_field field, unsigned int val)
{
	struct task_record *rows[OS4_MAX_BATCH];
	unsigned long flags;
	unsigned int i, j, need = 0;
	int ret = 0;

	if (!tasks || !nr || nr > ARRAY_SIZE(rows) || !os4_valid(field, val))
		return -EINVAL;

	/* Reserve the entire batch before changing any member. */
	raw_spin_lock_irqsave(&tag_lock, flags);
	for (i = 0; i < nr; ++i) {
		if (!tasks[i] || (READ_ONCE(tasks[i]->flags) & PF_EXITING)) {
			ret = -ESRCH;
			goto out;
		}
		for (j = 0; j < i; ++j)
			if (tasks[i] == tasks[j]) {
				ret = -EINVAL;
				goto out;
			}
		rows[i] = lookup(tasks[i]);
		if (val && !rows[i])
			need++;
	}
	if (need > available) {
		ret = -ENOSPC;
		goto out;
	}
	for (i = 0; i < nr; ++i) {
		struct task_record *row = rows[i];

		if (!row) {
			if (!val)
				continue;
			row = hlist_entry(unused_records.first, struct task_record, link);
			hlist_del_init(&row->link);
			available--;
			row->identity = (unsigned long)tasks[i];
			hash_add(by_task, &row->link, row->identity);
		}
		row->tag.value[field] = val;
		if (os4_empty(&row->tag))
			release_record(row);
	}
out:
	raw_spin_unlock_irqrestore(&tag_lock, flags);
	return ret;
}
EXPORT_SYMBOL_GPL(os4_update);

void os4_reset(enum os4_field field, int match)
{
	struct task_record *row;
	struct hlist_node *next;
	unsigned long flags;
	unsigned int bucket;

	if ((unsigned int)field >= NR_FIELDS)
		return;
	raw_spin_lock_irqsave(&tag_lock, flags);
	hash_for_each_safe(by_task, bucket, next, row, link) {
		if (match >= 0 && row->tag.value[field] != match)
			continue;
		row->tag.value[field] = 0;
		if (os4_empty(&row->tag))
			release_record(row);
	}
	raw_spin_unlock_irqrestore(&tag_lock, flags);
}
EXPORT_SYMBOL_GPL(os4_reset);

int plat_sched_set_group_id(struct task_struct *p, unsigned int id)
{
	return os4_set(p, GROUP, id);
}
EXPORT_SYMBOL_GPL(plat_sched_set_group_id);

unsigned int plat_sched_get_group_id(struct task_struct *p)
{
	return os4_read(p, GROUP);
}
EXPORT_SYMBOL_GPL(plat_sched_get_group_id);

bool plat_is_relaxed_rt(struct task_struct *p)
{
	int prio;

	if (!p || !READ_ONCE(sched_relaxed))
		return false;
	prio = READ_ONCE(p->prio);
	return prio >= 0 && prio < MAX_RT_PRIO && prio <= READ_ONCE(critical_rt_prio);
}
EXPORT_SYMBOL_GPL(plat_is_relaxed_rt);

/* An expired game window must never leave a persistent frequency request. */
static unsigned int game_group;
static unsigned int game_floor;
static u64 game_deadline;

void os4_game_hint(unsigned int group, unsigned int floor, u64 expires)
{
	unsigned long flags;

	if (!os4_valid(GROUP, group) || floor > OS4_UTIL_SCALE)
		return;
	raw_spin_lock_irqsave(&tag_lock, flags);
	game_group = group;
	game_floor = floor;
	game_deadline = expires;
	raw_spin_unlock_irqrestore(&tag_lock, flags);
}
EXPORT_SYMBOL_GPL(os4_game_hint);

unsigned int os4_game_floor(unsigned int group)
{
	unsigned long flags;
	unsigned int floor = 0;

	if (!group)
		return 0;
	raw_spin_lock_irqsave(&tag_lock, flags);
	if (game_group == group && ktime_get_ns() < game_deadline)
		floor = game_floor;
	raw_spin_unlock_irqrestore(&tag_lock, flags);
	return floor;
}
EXPORT_SYMBOL_GPL(os4_game_floor);

static int __init platform_start(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(records); ++i)
		hlist_add_head(&records[i].link, &unused_records);
	available = ARRAY_SIZE(records);
	return register_trace_android_vh_free_task(forget_task, NULL);
}

static void __exit platform_stop(void)
{
	unregister_trace_android_vh_free_task(forget_task, NULL);
	tracepoint_synchronize_unregister();
}
module_init(platform_start);
module_exit(platform_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale OS4 task policy registry");
