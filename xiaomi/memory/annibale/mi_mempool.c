// SPDX-License-Identifier: GPL-2.0-only
/*
 * Xiaomi mi_mempool (zhouwenhao), adapted from MiCode bixi-v-oss.
 *
 * A single-node, 4 KiB reserve for annibale. Only the worker allocates
 * reserve pages. Never take ownership of a page mid-free or fabricate
 * folio fields in vendor code. Only serve requests the reserve can meet.
 */
#include <linux/kasan-enabled.h>
#include <linux/kobject.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/pid.h>
#include <linux/sched/signal.h>
#include <linux/sizes.h>
#include <linux/swap.h>
#include <linux/sysfs.h>
#include <linux/vmstat.h>
#include <linux/workqueue.h>
#include <trace/hooks/mm.h>
#include <trace/hooks/sched.h>
#include "memory_policy.h"

#define PAGES_PER_MB (SZ_1M / PAGE_SIZE)
#define REFILL_INTERVAL_MS 300
#define MAX_PIDS 5
#define COUNT_USAGE BIT(0)
#define DEBUG_LOG BIT(1)
#define COUNT_CHECKS BIT(2)
#define ANY_ADJ (-2000)
#define SYSTEM_SERVER_INDEX 4

static const struct {
	const char *comm;
	int adj;
} whitelist[] = {
	{ "composer", -1000 }, { "surfaceflinger", -1000 },
	{ "com.miui.home", ANY_ADJ }, { "ndroid.systemui", ANY_ADJ },
	[SYSTEM_SERVER_INDEX] = { "system_server", -900 },
	{ ".globallauncher", ANY_ADJ },
	{ "droid.bluetooth", ANY_ADJ },
};

#define COMM_COUNT ARRAY_SIZE(whitelist)
#define PID_COUNT (COMM_COUNT + MAX_PIDS)

enum usage {
	RECLAIM_SUCCESS,
	RECLAIM_FAILED,
	OOM_SUCCESS,
	OOM_FAILED,
	NR_USAGE,
};

struct reserve {
	int order;
	int capacity;
	int direct_mark;
	spinlock_t lock;
	struct list_head pages;
	int count;
	atomic_t reclaim_count;
	atomic_t oom_count;
	atomic_t usage[PID_COUNT][NR_USAGE];
};

#define POOL(o, mb, mark) { .order = (o), .capacity = ((mb) * PAGES_PER_MB) >> (o), \
			    .direct_mark = ((mark) * PAGES_PER_MB) >> (o) }

static struct reserve pools[] = {
	POOL(0, 64, 17), POOL(1, 1, 1), POOL(4, 1, 1), POOL(5, 1, 1),
};

static struct kobject *pool_kobj;
static int config;
static int free_threshold_mb = 11;
static int direct_threshold_mb = -1;
static DEFINE_SPINLOCK(pid_lock);
static struct pid *allowed_pids[MAX_PIDS];
static atomic_t checks = ATOMIC_INIT(0);
static atomic_t failed[NR_PAGE_ORDERS];
static int refill_count, last_refill_count;
static u64 last_refill_ms;
static bool stopping;
static atomic_t pages_freed = ATOMIC_INIT(1);

static struct reserve *pool_for(int order)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(pools); i++)
		if (pools[i].order == order)
			return &pools[i];
	return NULL;
}

/* Compare references so that numeric PID reuse does not inherit a boost. */
static int whitelist_index(void)
{
	char comm[TASK_COMM_LEN];
	unsigned long flags;
	int i, adj;

	if (READ_ONCE(config) & COUNT_CHECKS)
		atomic_inc(&checks);
	spin_lock_irqsave(&pid_lock, flags);
	for (i = 0; i < MAX_PIDS; i++)
		if (allowed_pids[i] && allowed_pids[i] == task_tgid(current))
			break;
	spin_unlock_irqrestore(&pid_lock, flags);
	if (i < MAX_PIDS)
		return COMM_COUNT + i;

	/* Avoid acquiring task_lock() inside the allocator slow path. */
	for (i = 0; i < TASK_COMM_LEN - 1; i++)
		comm[i] = READ_ONCE(current->group_leader->comm[i]);
	comm[i] = '\0';
	adj = READ_ONCE(current->signal->oom_score_adj);
	for (i = 0; i < COMM_COUNT; i++)
		if ((whitelist[i].adj == ANY_ADJ || whitelist[i].adj == adj) &&
		    !strcmp(whitelist[i].comm, comm))
			return i;
	return -1;
}

static void mi_mempool_free_task(void *data, struct task_struct *task)
{
	struct pid *old = NULL;
	unsigned long flags;
	int i;

	if (task->pid != task->tgid)
		return;
	rcu_read_lock();
	spin_lock_irqsave(&pid_lock, flags);
	for (i = 0; i < MAX_PIDS; i++) {
		if (allowed_pids[i] && pid_nr(allowed_pids[i]) == task->tgid &&
		    !pid_task(allowed_pids[i], PIDTYPE_TGID)) {
			old = allowed_pids[i];
			allowed_pids[i] = NULL;
			break;
		}
	}
	spin_unlock_irqrestore(&pid_lock, flags);
	rcu_read_unlock();
	put_pid(old);
}

static long usable_pages(struct zone *zone)
{
	long nr = zone_page_state(zone, NR_FREE_PAGES);

	nr -= READ_ONCE(zone->nr_reserved_highatomic);
#ifdef CONFIG_CMA
	nr -= zone_page_state(zone, NR_FREE_CMA_PAGES);
#endif
	return max(nr, 0L);
}

static bool can_refill(struct reserve *pool)
{
	struct zone *zone = &NODE_DATA(numa_node_id())->node_zones[ZONE_NORMAL];

	return managed_zone(zone) &&
	       usable_pages(zone) > high_wmark_pages(zone) + (1UL << pool->order);
}

static void pool_add(struct reserve *pool, struct page *page)
{
	unsigned long flags;

	spin_lock_irqsave(&pool->lock, flags);
	list_add(&page->lru, &pool->pages);
	pool->count++;
	spin_unlock_irqrestore(&pool->lock, flags);
}

static struct page *pool_take(struct reserve *pool, int floor)
{
	unsigned long flags;
	struct page *page = NULL;

	spin_lock_irqsave(&pool->lock, flags);
	if (pool->count > floor) {
		page = list_first_entry(&pool->pages, struct page, lru);
		list_del_init(&page->lru);
		pool->count--;
	}
	spin_unlock_irqrestore(&pool->lock, flags);
	return page;
}

/*
 * The hook runs inside free paths, potentially under allocator locks. Signal
 * progress only. The worker owns the retry timer and never calls reclaim.
 */
static void mi_mempool_refill_check(void *data, struct page *page, int order,
				    int migratetype, bool *bypass)
{
	if (!*bypass && !atomic_read(&pages_freed))
		atomic_set(&pages_freed, 1);
}

static void refill_pools(struct work_struct *work);
static DECLARE_DELAYED_WORK(refill_work, refill_pools);

static void refill_pools(struct work_struct *work)
{
	const gfp_t gfp = (GFP_HIGHUSER | __GFP_ZERO | __GFP_NOWARN | __GFP_NORETRY) &
			  ~__GFP_RECLAIM;
	bool retry = false;
	int i, filled = 0;

	if (!atomic_xchg(&pages_freed, 0))
		goto wait_for_pages;
	for (i = 0; i < ARRAY_SIZE(pools); i++) {
		struct reserve *pool = &pools[i];
		int budget = pool->capacity;

		while (READ_ONCE(pool->count) < pool->capacity && budget-- > 0) {
			struct page *page;

			if (READ_ONCE(stopping))
				return;
			if (!can_refill(pool))
				break;
			page = alloc_pages(gfp, pool->order);
			if (!page)
				break;
			pool_add(pool, page);
			filled += 1 << pool->order;
			cond_resched();
		}
		if (pool->order <= 1 && READ_ONCE(pool->count) < pool->capacity * 4 / 5)
			retry = true;
	}
	WRITE_ONCE(last_refill_ms, ktime_to_ms(ktime_get()));
	WRITE_ONCE(last_refill_count, filled);
	WRITE_ONCE(refill_count, refill_count + 1);
	if (READ_ONCE(config) & DEBUG_LOG)
		pr_info_ratelimited("mi_mempool: refilled %d pages\n", filled);
	if (!retry)
		return;
wait_for_pages:
	if (!READ_ONCE(stopping))
		schedule_delayed_work(&refill_work, msecs_to_jiffies(REFILL_INTERVAL_MS));
}

/* Limit direct reclaim only when the node is genuinely under pressure. */
static int reclaim_floor(struct reserve *pool, int index)
{
	pg_data_t *pgdat = NODE_DATA(numa_node_id());
	unsigned long avail = 0, min_pages = 0, direct, low;
	int i, threshold = READ_ONCE(direct_threshold_mb);

	for (i = 0; i <= ZONE_NORMAL; i++) {
		struct zone *zone = &pgdat->node_zones[i];

		if (!managed_zone(zone))
			continue;
		avail += usable_pages(zone);
		min_pages += min_wmark_pages(zone);
	}

	low = READ_ONCE(free_threshold_mb) * PAGES_PER_MB;
	direct = threshold < 0 ? max(low, min_pages + 10 * PAGES_PER_MB) :
				 threshold * PAGES_PER_MB;
	return pool_minimum(avail, low, direct, pool->capacity, pool->direct_mark,
			    pool->order, index == SYSTEM_SERVER_INDEX);
}

static void allocate_reserve(gfp_t gfp, int order, struct page **page, bool oom)
{
	struct reserve *pool;
	int index = -1, floor = 0;

	if (*page || (unsigned int)order >= NR_PAGE_ORDERS ||
	    (gfp & (__GFP_DMA | __GFP_DMA32 | __GFP_ZEROTAGS)) ||
	    (kasan_hw_tags_enabled() && (gfp & __GFP_SKIP_KASAN)) ||
	    (oom && (gfp & __GFP_NOWARN)))
		return;
	pool = pool_for(order);
	if (!pool)
		return;
	if (!oom) {
		if (order > 1 || (current->flags & PF_KTHREAD) || fatal_signal_pending(current))
			return;
		index = whitelist_index();
		if (index < 0)
			return;
		floor = reclaim_floor(pool, index);
	} else if (READ_ONCE(config) & COUNT_USAGE) {
		index = whitelist_index();
	}
	*page = pool_take(pool, floor);
	if (*page) {
		if (order && (gfp & __GFP_COMP))
			prep_compound_page(*page, order);
		atomic_inc(oom ? &pool->oom_count : &pool->reclaim_count);
	} else if (oom) {
		atomic_inc(&failed[order]);
	}
	if (index >= 0 && (READ_ONCE(config) & COUNT_USAGE))
		atomic_inc(&pool->usage[index][(oom ? OOM_SUCCESS : RECLAIM_SUCCESS) + !*page]);
	if (READ_ONCE(pool->count) < pool->capacity * 4 / 5 && !READ_ONCE(stopping))
		schedule_delayed_work(&refill_work, msecs_to_jiffies(REFILL_INTERVAL_MS));
}

static void mi_mempool_alloc_reclaim(void *data, gfp_t gfp, int order, int alloc_flags,
				     int migratetype, struct page **page)
{
	allocate_reserve(gfp, order, page, false);
}

static void mi_mempool_alloc_oom(void *data, gfp_t gfp, int order, int alloc_flags,
				 int migratetype, struct page **page)
{
	allocate_reserve(gfp, order, page, true);
}

static void clear_allowed_pids(void)
{
	struct pid *old[MAX_PIDS];
	unsigned long flags;
	int i;

	spin_lock_irqsave(&pid_lock, flags);
	for (i = 0; i < MAX_PIDS; i++) {
		old[i] = allowed_pids[i];
		allowed_pids[i] = NULL;
	}
	spin_unlock_irqrestore(&pid_lock, flags);
	for (i = 0; i < MAX_PIDS; i++)
		put_pid(old[i]);
}

static ssize_t pids_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	int i, count = 0;
	unsigned long flags;

	spin_lock_irqsave(&pid_lock, flags);
	for (i = 0; i < MAX_PIDS; i++)
		if (allowed_pids[i])
			count += sysfs_emit_at(buf, count, "%d-%d ", i, pid_nr(allowed_pids[i]));
	spin_unlock_irqrestore(&pid_lock, flags);
	return count + sysfs_emit_at(buf, count, "\n");
}

static ssize_t pids_store(struct kobject *kobj, struct kobj_attribute *attr,
			  const char *buf, size_t count)
{
	struct pid *pid = NULL, *old = NULL;
	int nr, i, empty = -1, ret = 0;
	unsigned long flags;

	if (kstrtoint(buf, 10, &nr) || nr == INT_MIN)
		return -EINVAL;
	if (!nr) {
		clear_allowed_pids();
		return count;
	}
	if (nr > 0) {
		pid = find_get_pid(nr);
		if (!pid)
			return -ESRCH;
	}
	rcu_read_lock();
	spin_lock_irqsave(&pid_lock, flags);
	if (pid && !pid_task(pid, PIDTYPE_TGID)) {
		ret = -ESRCH;
		goto out;
	}
	for (i = 0; i < MAX_PIDS; i++) {
		if (!allowed_pids[i]) {
			if (empty < 0)
				empty = i;
		} else if (pid && pid == allowed_pids[i]) {
			goto out;
		} else if (nr < 0 && pid_nr(allowed_pids[i]) == -nr) {
			old = allowed_pids[i];
			allowed_pids[i] = NULL;
			goto out;
		}
	}
	if (!pid) {
		ret = -ENOENT;
	} else if (empty < 0) {
		ret = -ENOSPC;
	} else {
		allowed_pids[empty] = pid;
		pid = NULL;
	}
out:
	spin_unlock_irqrestore(&pid_lock, flags);
	rcu_read_unlock();
	put_pid(old);
	put_pid(pid);
	if (ret)
		return ret;
	return count;
}

static ssize_t config_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%d\n", READ_ONCE(config));
}

static ssize_t config_store(struct kobject *kobj, struct kobj_attribute *attr,
			    const char *buf, size_t count)
{
	int val;

	if (kstrtoint(buf, 0, &val) || val < 0 || val > 7)
		return -EINVAL;
	WRITE_ONCE(config, val);
	return count;
}

static ssize_t direct_reclaim_threshold_mb_show(struct kobject *kobj,
					       struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "try_to_free_pages_threshold:%dmb\n"
			  "direct_reclaim_threshold:%dmb\n"
			  "# echo format: echo 'id threshold_mb' > direct_reclaim_threshold_mb\n"
			  "# id = 0, modify try_to_free_pages_threshold, id = 1, modify direct_reclaim_threshold\n",
			  READ_ONCE(free_threshold_mb), READ_ONCE(direct_threshold_mb));
}

static ssize_t direct_reclaim_threshold_mb_store(struct kobject *kobj,
						struct kobj_attribute *attr,
						const char *buf, size_t count)
{
	int id, val;
	char text[40], *sep, *start;

	if (!count || count >= sizeof(text))
		return -EINVAL;
	memcpy(text, buf, count);
	text[count] = '\0';
	start = strim(text);
	sep = strpbrk(start, " \t");
	if (!sep)
		return -EINVAL;
	*sep++ = '\0';
	if (kstrtoint(start, 10, &id) || kstrtoint(skip_spaces(sep), 10, &val) ||
	    !valid_pool_threshold(id, val, totalram_pages() / PAGES_PER_MB))
		return -EINVAL;
	if (id)
		WRITE_ONCE(direct_threshold_mb, val);
	else
		WRITE_ONCE(free_threshold_mb, val);
	return count;
}

static ssize_t general_stat_info_show(struct kobject *kobj, struct kobj_attribute *attr,
				      char *buf)
{
	int i, n, total = 0, pcount[ARRAY_SIZE(pools)];

	for (i = 0; i < ARRAY_SIZE(pools); i++) {
		pcount[i] = READ_ONCE(pools[i].count);
		total += pcount[i] << pools[i].order;
	}
	n = sysfs_emit(buf, "total_page_num: %d\nlast_refill: %llu %d %d\n",
		       total, READ_ONCE(last_refill_ms), READ_ONCE(last_refill_count),
		       READ_ONCE(refill_count));
	for (i = 0; i < ARRAY_SIZE(pools); i++) {
		struct reserve *p = &pools[i];

		n += sysfs_emit_at(buf, n, "order-%d: %d %d %d %d %d %d\n",
				   p->order, pcount[i], atomic_read(&p->reclaim_count),
				   atomic_read(&p->oom_count), p->capacity * 4 / 5,
				   p->capacity, p->direct_mark);
	}
	n += sysfs_emit_at(buf, n, "whitelist_checks: %d\noom_use_failure_count:",
			   atomic_read(&checks));
	total = 0;
	for (i = 0; i < NR_PAGE_ORDERS; i++) {
		int count = atomic_read(&failed[i]);

		n += sysfs_emit_at(buf, n, " %d:%d", i, count);
		total += count;
	}
	return n + sysfs_emit_at(buf, n, " %d\n", total);
}

static ssize_t process_use_count_show(struct kobject *kobj, struct kobj_attribute *attr,
				      char *buf)
{
	int i, j, n = 0;

	for (i = 0; i < PID_COUNT; i++) {
		if (i < COMM_COUNT)
			n += sysfs_emit_at(buf, n, "comm:%s\n", whitelist[i].comm);
		else
			n += sysfs_emit_at(buf, n, "comm:pid-%d\n", i - (int)COMM_COUNT);
		for (j = 0; j < ARRAY_SIZE(pools); j++) {
			atomic_t *row = pools[j].usage[i];

			n += sysfs_emit_at(buf, n, "order-%d:%d %d %d %d %d\n",
					pools[j].order, atomic_read(&row[RECLAIM_SUCCESS]),
					atomic_read(&row[RECLAIM_FAILED]),
					atomic_read(&row[OOM_SUCCESS]),
					atomic_read(&row[OOM_FAILED]), pools[j].direct_mark);
		}
	}
	return n;
}

#define POOL_RW(name) static struct kobj_attribute name##_attr = \
	__ATTR(name, 0660, name##_show, name##_store)
#define POOL_RO(name) static struct kobj_attribute name##_attr = \
	__ATTR(name, 0440, name##_show, NULL)
POOL_RW(config);
POOL_RW(pids);
POOL_RW(direct_reclaim_threshold_mb);
POOL_RO(general_stat_info);
POOL_RO(process_use_count);

static struct attribute *attrs[] = {
	&config_attr.attr, &pids_attr.attr, &direct_reclaim_threshold_mb_attr.attr,
	&general_stat_info_attr.attr, &process_use_count_attr.attr, NULL,
};

static const struct attribute_group pool_attrs = { .attrs = attrs };

static void release_pools(void)
{
	int i;

	cancel_delayed_work_sync(&refill_work);
	for (i = 0; i < ARRAY_SIZE(pools); i++) {
		struct page *page;

		while ((page = pool_take(&pools[i], 0)))
			__free_pages(page, pools[i].order);
	}
	clear_allowed_pids();
}

static int __init mi_mempool_init(void)
{
	int i, ret;

	for (i = 0; i < ARRAY_SIZE(pools); i++) {
		INIT_LIST_HEAD(&pools[i].pages);
		spin_lock_init(&pools[i].lock);
	}
	pool_kobj = kobject_create_and_add("mi_mempool", kernel_kobj);
	if (!pool_kobj)
		return -ENOMEM;
	ret = register_trace_android_vh_free_task(mi_mempool_free_task, NULL);
	if (ret)
		goto put;
	ret = register_trace_android_vh_free_unref_page_bypass(mi_mempool_refill_check, NULL);
	if (ret)
		goto remove_task;
	ret = register_trace_android_vh_alloc_pages_failure_bypass(mi_mempool_alloc_oom, NULL);
	if (ret)
		goto remove_free;
	ret = register_trace_android_vh_alloc_pages_reclaim_bypass(mi_mempool_alloc_reclaim,
								 NULL);
	if (ret)
		goto remove_failure;
	ret = sysfs_create_group(pool_kobj, &pool_attrs);
	if (!ret) {
		schedule_delayed_work(&refill_work, 0);
		return 0;
	}
	unregister_trace_android_vh_alloc_pages_reclaim_bypass(mi_mempool_alloc_reclaim, NULL);
remove_failure:
	unregister_trace_android_vh_alloc_pages_failure_bypass(mi_mempool_alloc_oom, NULL);
remove_free:
	unregister_trace_android_vh_free_unref_page_bypass(mi_mempool_refill_check, NULL);
remove_task:
	unregister_trace_android_vh_free_task(mi_mempool_free_task, NULL);
	WRITE_ONCE(stopping, true);
	tracepoint_synchronize_unregister();
	release_pools();
put:
	kobject_put(pool_kobj);
	return ret;
}

static void __exit mi_mempool_exit(void)
{
	WRITE_ONCE(stopping, true);
	sysfs_remove_group(pool_kobj, &pool_attrs);
	unregister_trace_android_vh_alloc_pages_reclaim_bypass(mi_mempool_alloc_reclaim, NULL);
	unregister_trace_android_vh_alloc_pages_failure_bypass(mi_mempool_alloc_oom, NULL);
	unregister_trace_android_vh_free_unref_page_bypass(mi_mempool_refill_check, NULL);
	unregister_trace_android_vh_free_task(mi_mempool_free_task, NULL);
	tracepoint_synchronize_unregister();
	release_pools();
	kobject_put(pool_kobj);
}

module_init(mi_mempool_init);
module_exit(mi_mempool_exit);
MODULE_LICENSE("GPL");
MODULE_AUTHOR("zhouwenhao");
MODULE_DESCRIPTION("Page reserves for core apps and allocation failures on annibale");
