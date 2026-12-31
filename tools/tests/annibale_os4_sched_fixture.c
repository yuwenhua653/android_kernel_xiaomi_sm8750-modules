// SPDX-License-Identifier: GPL-2.0-only
/* Userspace boundary for actual module code, not a scheduler or RCU simulator. */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/types.h>

typedef uint32_t u32;
typedef uint64_t u64;
#define __init
#define __exit
#define __user
#define MODULE_LICENSE(...)
#define MODULE_DESCRIPTION(...)
#define MODULE_PARM_DESC(...)
#define __MODULE_PARM_TYPE(...)
#define EXPORT_SYMBOL_GPL(...)
#define module_param(...)
#define module_param_cb(name, ops, arg, perm) \
	static const void *const use_##name __attribute__((unused)) = ops
#define module_init(...)
#define module_exit(...)
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v, x) ((v) = (x))
#define smp_load_acquire(p) (*(p))
#define smp_store_release(p, v) (*(p) = (v))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof(*(a)))
#define BIT(n) (1UL << (n))
#define max(a,b) ({ __auto_type ma = (a); __auto_type mb = (b); ma > mb ? ma : mb; })
#define min(a,b) ((a) < (b) ? (a) : (b))
#define max_t(t,a,b) max((t)(a),(t)(b))
#define PAGE_SIZE 4096
#define MAX_RT_PRIO 100
#define CAP_SYS_NICE 23
#define PF_EXITING 4
#define PF_KTHREAD 8
#define THIS_MODULE 1
#define MISC_DYNAMIC_MINOR 255
#define HZ 100
#define CONFIG_COMPAT 1
#define compat_ptr_ioctl 1
#define NOTIFY_OK 1
#define GFP_NOIO 1
#define MEMCG_RECLAIM_PROACTIVE 4
#define SWAP_CLUSTER_MAX 32
#define default_llseek 1
#define time_before(x,y) ((long)((x) - (y)) < 0)
#define WRITE_BUF(b,f,x) snprintf((b), PAGE_SIZE, (f), (x))
#define sysfs_emit(b,...) sprintf(b,__VA_ARGS__)

static int rcu, locks, syncs, trace_active, fail_trace, fail_misc, misc_active;
static bool privileged = true, fail_proc, proc_active, task_context = true;
static unsigned long jiffies = 100;
static u64 clock_ns;
#define ktime_get_ns() clock_ns
#define rcu_read_lock() (++rcu)
#define rcu_read_unlock() assert(--rcu >= 0)
#define CAP_SYS_RESOURCE 24
#define capable(cap) (privileged && ((cap) == CAP_SYS_NICE || (cap) == CAP_SYS_RESOURCE))
#define in_task() task_context
#define DEFINE_RAW_SPINLOCK(x) int x
#define DEFINE_SPINLOCK(x) int x
#define DECLARE_RWSEM(x) int x
#define raw_spin_lock_irqsave(x,f) do { (f) = 1; assert(!(*(x))++); locks++; } while (0)
#define raw_spin_unlock_irqrestore(x,f) do { assert((f) && --(*(x)) == 0); locks--; } while (0)
#define spin_lock_irqsave raw_spin_lock_irqsave
#define spin_unlock_irqrestore raw_spin_unlock_irqrestore
#define down_read(x) assert(!(*(x))++)
#define up_read(x) assert(! --(*(x)))
#define down_write down_read
#define up_write up_read
#define tracepoint_synchronize_unregister() (++syncs)
struct binder_proc;
struct binder_transaction;
struct task_struct;
#define TRACE(name,...) \
static int register_trace_##name(void (*cb)(__VA_ARGS__), void *ctx) \
{ \
	assert(cb && !ctx); \
	if (fail_trace && --fail_trace == 0) return -ENODEV; \
	trace_active++; return 0; \
} \
static void unregister_trace_##name(void (*cb)(__VA_ARGS__), void *ctx) \
{ \
	assert(cb && !ctx && --trace_active >= 0); \
}
TRACE(android_vh_free_task)
TRACE(android_vh_free_oem_binder_struct)
TRACE(android_vh_binder_restore_priority)
TRACE(android_vh_binder_transaction_received)
TRACE(android_vh_binder_proc_transaction_finish, void *, struct binder_proc *, struct binder_transaction *, struct task_struct *, bool, bool)
TRACE(android_vh_map_util_freq)
TRACE(sched_stat_runtime)
TRACE(android_vh_blk_mq_delay_run_hw_queue)
TRACE(android_vh_blk_mq_kick_requeue_list)
TRACE(android_vh_mm_direct_reclaim_exit)

struct kernel_param { void *arg; };
struct kernel_param_ops {
	int (*set)(const char *, const struct kernel_param *);
	int (*get)(char *, const struct kernel_param *);
};
typedef long long atomic64_t;
#define ATOMIC64_INIT(x) (x)
#define atomic64_inc(x) (++*(x))
#define atomic64_read(x) (*(atomic64_t *)(x))
struct notifier_block {
	int (*notifier_call)(struct notifier_block *, unsigned long, void *);
};
#define ATOMIC_NOTIFIER_HEAD(x) struct notifier_block *x
static int atomic_notifier_chain_register(struct notifier_block **ptr, struct notifier_block *nb)
{
	assert(!*ptr);
	*ptr = nb;
	return 0;
}
static int atomic_notifier_chain_unregister(struct notifier_block **ptr, struct notifier_block *nb)
{
	assert(*ptr == nb);
	*ptr = NULL;
	return 0;
}
#define atomic_notifier_call_chain(ptr,level,p) \
	do { if (*(ptr)) (*(ptr))->notifier_call(*(ptr), level, p); } while (0)

static int kstrtobool(const char *value, bool *state)
{
	if (!strcmp(value, "1")) *state = true;
	else if (!strcmp(value, "0")) *state = false;
	else return -EINVAL;
	return 0;
}
#define kstrtobool_from_user(b,n,p) kstrtobool(b,p)
static int param_get_bool(char *out, const struct kernel_param *kp)
{
	return sprintf(out, "%d", *(bool *)kp->arg);
}

static int objects, published;
static bool fail_kobject, fail_sysfs;
struct kobject { const char *name; };
struct attribute { const char *name; unsigned int mode; };
struct kobj_attribute {
	struct attribute attr;
	ssize_t (*show)(struct kobject *, struct kobj_attribute *, char *);
	ssize_t (*store)(struct kobject *, struct kobj_attribute *, const char *, size_t);
};
#define __ATTR(n,mode,read,write) { { #n, mode }, read, write }
#define kernel_kobj NULL
static struct kobject *kobject_create_and_add(const char *name, struct kobject *parent)
{
	static struct kobject storage[6];

	if (fail_kobject) return NULL;
	assert(objects >= 0 && objects < 6);
	storage[objects].name = name;
	return &storage[objects++];
}
static int sysfs_create_file(struct kobject *k, struct attribute *attr)
{
	assert(k && attr && attr->mode == 0600);
	if (fail_sysfs) return -EIO;
	published++;
	return 0;
}
#define sysfs_remove_file(k,attr) assert(--published >= 0)
#define kobject_put(k) assert(--objects >= 0)
static int kstrtouint(const char *src, unsigned int base, unsigned int *out)
{
	char suffix;
	return sscanf(src, "%u %c", out, &suffix) == 1 ? 0 : -EINVAL;
}
static int param_set_uint(const char *src, const struct kernel_param *kp)
{
	return kstrtouint(src, 0, kp->arg);
}
static int param_get_uint(char *out, const struct kernel_param *kp)
{
	return sprintf(out, "%u\n", *(unsigned int *)kp->arg);
}
static const struct kernel_param_ops param_ops_uint = {
	.set = param_set_uint, .get = param_get_uint,
};

struct file { void *private_data; };
struct file_operations {
	int owner;
	long (*unlocked_ioctl)(struct file *, unsigned int, unsigned long);
	int compat_ioctl;
};
struct miscdevice {
	int minor;
	const char *name;
	const struct file_operations *fops;
	int mode;
};
static int misc_register(struct miscdevice *dev)
{
	assert(dev->mode == 0600);
	if (fail_misc && --fail_misc == 0) return -ENOSPC;
	misc_active++;
	return 0;
}
#define misc_deregister(dev) assert(--misc_active >= 0)
struct proc_dir_entry { int id; };
struct proc_ops {
	ssize_t (*proc_read)(struct file *, char *, size_t, loff_t *);
	ssize_t (*proc_write)(struct file *, const char *, size_t, loff_t *);
	int proc_lseek;
};
static struct proc_dir_entry *proc_create(const char *name, int mode, void *root,
					  const struct proc_ops *ops)
{
	static struct proc_dir_entry entry;
	assert(!strcmp(name, "mikblockd_enable") && mode == 0600 && !root && ops);
	if (fail_proc) return NULL;
	proc_active = true;
	return &entry;
}
#define proc_remove(x) do { assert((x) && proc_active); proc_active = false; } while (0)
static ssize_t simple_read_from_buffer(char *buf, size_t n, loff_t *pos, const char *src, size_t len)
{
	if (*pos || n < len) return 0;
	memcpy(buf, src, len);
	*pos += len;
	return len;
}
static int copy_from_user(void *dst, const void *src, size_t size)
{
	if (!dst || !src) return 1;
	memcpy(dst, src, size);
	return 0;
}
#define copy_to_user copy_from_user

struct hlist_node { struct hlist_node *next, **prev; };
struct hlist_head { struct hlist_node *first; };
static void hlist_add_head(struct hlist_node *n, struct hlist_head *head)
{
	n->next = head->first;
	if (n->next) n->next->prev = &n->next;
	head->first = n;
	n->prev = &head->first;
}
static void hlist_del_init(struct hlist_node *n)
{
	*n->prev = n->next;
	if (n->next) n->next->prev = n->prev;
	n->prev = NULL;
	n->next = NULL;
}
#define HLIST_HEAD(name) struct hlist_head name
#define DEFINE_HASHTABLE(name,b) struct hlist_head name[1U << (b)]
#define hash_index(tbl,key) (((key) >> 3) % ARRAY_SIZE(tbl))
#define hash_add(tbl,n,key) hlist_add_head(n, &(tbl)[hash_index(tbl,key)])
#define hash_del hlist_del_init
#define hlist_entry(n,t,f) ((t *)((char *)(n) - offsetof(t,f)))
#define hash_for_each_possible(tbl,row,f,key) \
	for (struct hlist_node *it = (tbl)[hash_index(tbl,key)].first; \
	     it && ((row) = hlist_entry(it, __typeof__(*(row)), f)); it = it->next)
#define hash_for_each_safe(tbl,b,next_node,row,f) \
	for ((b) = 0; (b) < ARRAY_SIZE(tbl); ++(b)) \
		for (struct hlist_node *it = (tbl)[b].first; \
		     it && ((row) = hlist_entry(it, __typeof__(*(row)), f)) && \
		     (((next_node) = it->next), 1); it = (next_node))

struct mem_cgroup { struct { int refs; bool dying; } css; bool root; };
struct task_struct {
	pid_t pid;
	struct task_struct *group_leader;
	unsigned int flags;
	int refs, prio;
	u64 start_boottime;
	void *mm;
	struct mem_cgroup *memcg;
};
static struct task_struct tasks[270], *current;
static struct task_struct *find_task_by_vpid(pid_t pid)
{
	assert(rcu);
	return pid > 0 && pid <= ARRAY_SIZE(tasks) ? &tasks[pid - 1] : NULL;
}
#define get_task_struct(p) (++(p)->refs)
static void put_task_struct(struct task_struct *p) { assert(--p->refs >= 0); }
#define thread_group_leader(p) ((p)->group_leader == (p))
#define for_each_thread(p,t) for (t = tasks; t < tasks + ARRAY_SIZE(tasks); ++t) \
	if ((t)->group_leader == (p))
struct binder_transaction { int id; };
struct binder_proc;
struct binder_thread;

#define nr_cpu_ids 4U
#define WORK_CPU_UNBOUND 4
struct cpumask { unsigned int bits; };
typedef struct cpumask cpumask_t;
static cpumask_t possible = { 15 }, active = { 15 };
#define cpu_possible_mask (&possible)
#define cpu_active_mask (&active)
#define for_each_possible_cpu(i) for ((i) = 0; (i) < nr_cpu_ids; (i)++)
#define cpu_possible(i) ((i) < nr_cpu_ids && (BIT(i) & possible.bits))
#define cpumask_test_cpu(i,m) ((m)->bits & BIT(i))
#define cpumask_copy(dst,src) (*(dst) = *(src))
#define cpumask_set_cpu(cpu,m) ((m)->bits |= BIT(cpu))
#define cpumask_clear(m) ((m)->bits = 0)
#define cpumask_empty(m) (!(m)->bits)
#define cpumask_subset(a,b) (!((a)->bits & ~(b)->bits))
#define cpumask_pr_args(m) 4, (m)->bits
#define for_each_cpu_and(i,a,b) for_each_possible_cpu(i) \
	if (cpumask_test_cpu(i,a) && cpumask_test_cpu(i,b))
static unsigned int cpumask_first_and(cpumask_t *a, cpumask_t *b)
{
	unsigned int i;
	for_each_cpu_and(i,a,b) return i;
	return nr_cpu_ids;
}
static int cpulist_parse(const char *v, cpumask_t *mask)
{
	if (!strcmp(v, "2")) mask->bits = 4;
	else if (!strcmp(v, "7")) mask->bits = 128;
	else return -EINVAL;
	return 0;
}
#define scnprintf(b,n,f,...) snprintf(b,n,"%d",0)
static unsigned int local_cpu;
#define raw_smp_processor_id() local_cpu
#define arch_scale_cpu_capacity(c) (400UL + 150UL * (c))
struct cpufreq_policy { cpumask_t *cpus; };

struct work_struct { void (*fn)(struct work_struct *); bool queued; };
#define DECLARE_WORK(name,fn) struct work_struct name = { fn, false }
struct delayed_work { int cpu; };
struct blk_mq_hw_ctx { cpumask_t *cpumask; struct delayed_work run_work; };
struct request_queue { struct delayed_work requeue_work; };
static int kblockd_mod_delayed_work_on(int cpu, struct delayed_work *dw, unsigned long delay)
{
	assert(!delay);
	dw->cpu = cpu;
	return 0;
}
static int worker_cpu;
static bool fail_queue;
#define system_wq 1
static bool queue_work_on(int cpu, int queue, struct work_struct *work)
{
	assert(queue && !work->queued);
	if (fail_queue) return false;
	worker_cpu = cpu;
	work->queued = true;
	return true;
}
static void flush_work(struct work_struct *work)
{
	if (work->queued) {
		work->queued = false;
		work->fn(work);
	}
}
#define mem_cgroup_from_task(p) ((p)->memcg)
#define mem_cgroup_is_root(m) ((m)->root)
#define css_tryget_online(c) (!(c)->dying && ++(c)->refs)
#define css_is_dying(c) ((c)->dying)
#define css_put(c) assert(--(c)->refs >= 0)
static unsigned long try_to_free_mem_cgroup_pages(struct mem_cgroup *target,
		unsigned long pages, unsigned int gfp, int opts)
{
	assert(!target->root && target->css.refs && pages == 32 && gfp == GFP_NOIO);
	assert(opts == MEMCG_RECLAIM_PROACTIVE);
	return 7;
}

#include "perf_actuator.c"
/* Distinct static variables in the provider and mi_game modules. */
#define game_group hint_group
#include "plat_common.c"
#undef game_group
#include "rtg.c"
#include "vip_sched.c"
#include "xr_qi.c"
#include "xr_qs.c"
#include "mi_game.c"
#define enabled io_enabled
#include "mi_wq_dynamic_priority.c"
#undef enabled
#define enabled reclaim_enabled
#define set_cpus reclaim_set_cpus
#include "mi_reclaim.c"
#undef set_cpus
#undef enabled

static struct file actuator_file = { &main_dev }, fbt_file = { &fbt_dev };
#define ACT(cmd,arg) dispatch(&actuator_file, cmd, (unsigned long)(arg))
#define FBT(cmd,arg) dispatch(&fbt_file, cmd, (unsigned long)(arg))

static void check_registration(void)
{
	unsigned int i;
	unsigned int conflict = commands[3].cmd;

	fail_misc = 2;
	assert(perf_start() == -ENOSPC && !misc_active);
	assert(!perf_start() && misc_active == 2);
	assert(!platform_start() && trace_active == 1);
	assert(register_perf_actuator(0, attach_one) == -EINVAL);
	assert(register_perf_actuator(_IOW('x', 42, int), attach_one) == -EINVAL);
	assert(register_perf_actuator(_IOW('x', 2, int), NULL) == -EINVAL);
	assert(!register_perf_actuator(conflict, clear_group));
	assert(rtg_start() == -EBUSY);
	assert(!actuator[2].fn && !actuator[3].fn && !actuator[4].fn);
	assert(actuator[7].fn == clear_group);
	assert(!unregister_perf_actuator(conflict));
	assert(unregister_perf_actuator(conflict) == -ENOENT);
	assert(!rtg_start() && !vip_start());
	assert(vip_start() == -EBUSY);
	for (i = 1; i <= 4; ++i) {
		fail_trace = i;
		assert(qi_start() == -ENODEV);
		assert(trace_active == 1 && !fbt[7].fn);
	}
	assert(!register_xr_fbt(qi_commands[1].cmd, query_process));
	assert(qi_start() == -EBUSY && !fbt[7].fn && fbt[8].fn == query_process);
	assert(trace_active == 1 && !unregister_xr_fbt(qi_commands[1].cmd));
	fail_kobject = true;
	assert(qi_start() == -ENOMEM && trace_active == 1 && !objects && !fbt[7].fn);
	fail_kobject = false;
	assert(!qi_start() && trace_active == 5 && published == 1);
	fail_trace = 1;
	assert(qs_start() == -ENODEV && !qi_events);
	fail_sysfs = true;
	assert(qs_start() == -EIO && trace_active == 5 && objects == 1 && !qi_events);
	fail_sysfs = false;
	assert(!qs_start() && qi_events == &observer);
	assert(!game_start());
	fail_trace = 2;
	assert(priority_start() == -ENODEV && trace_active == 7);
	fail_proc = true;
	assert(priority_start() == -ENOMEM && !proc_active && trace_active == 7);
	fail_proc = false;
	assert(!priority_start() && proc_active);
	fail_trace = 1;
	assert(reclaim_start() == -ENODEV && objects == 2 && published == 2);
	assert(!reclaim_start() && trace_active == 10 && published == 3);
	assert(!strcmp(qi_root->name, "qos_inherit") && !strcmp(qs_root->name, "qos_sched"));
	assert(!strcmp(reclaim_root->name, "mi_reclaim"));
}

static void check_groups(void)
{
	struct rtg_task one = { 1, 13 };
	struct rtg_pair pair = { 13, 5 };
	struct rtg_batch many = { 13, 2, { 2, 3 } };
	struct vip_request vip = { 1, 3 };
	struct task_struct *p = current;
	cpumask_t mask;
	u32 group = 13;
	unsigned int i;

	assert(commands[0].cmd == 0x40087802U && commands[4].cmd == 0x40447825U);
	assert(SET_VIP == 0x4008781eU);
	privileged = false;
	assert(ACT(0x40087802U, &one) == -EPERM);
	privileged = true;
	assert(ACT(0x40047802U, &one) == -ENOTTY);
	assert(ACT(0x80087802U, &one) == -ENOTTY);
	assert(ACT(0x40087802U, NULL) == -EFAULT);
	one.group = -1;
	assert(ACT(0x40087802U, &one) == -EINVAL);
	one.group = 13;
	assert(!ACT(0x40087802U, &one) && plat_sched_get_group_id(p) == 13);
	assert(!ACT(0x40087803U, &pair));
	os_cpu_get_group_prefer_cpus(p, &mask);
	assert(mask.bits == 5 && !os_cpu_can_migrate_task(p, 0, 1));
	assert(os_cpu_can_migrate_task(p, 1, 2) && !os_cpu_can_migrate_task(p, 0, 4));
	pair.value = 16;
	assert(ACT(0x40087803U, &pair) == -EINVAL);
	pair.value = 1025;
	assert(ACT(0x40087804U, &pair) == -EINVAL);
	pair.value = 720;
	assert(!ACT(0x40087804U, &pair) && os_cpu_get_group_prefer_util(p) == 720);
	many.nr = OS4_MAX_BATCH + 1;
	assert(ACT(0x40447825U, &many) == -EINVAL);
	many.nr = 2;
	many.pid[1] = 2;
	assert(ACT(0x40447825U, &many) == -EINVAL);
	many.pid[1] = 300;
	assert(ACT(0x40447825U, &many) == -ESRCH && !plat_sched_get_group_id(&tasks[1]));
	many.pid[1] = 3;
	tasks[2].flags = PF_EXITING;
	assert(ACT(0x40447825U, &many) == -ESRCH && !plat_sched_get_group_id(&tasks[1]));
	tasks[2].flags = 0;
	assert(!ACT(0x40447825U, &many));
	assert(!ACT(SET_VIP, &vip) && get_vip_prio(p) == 3);
	vip.prio = OS4_MAX_VIP + 1;
	assert(ACT(SET_VIP, &vip) == -EINVAL);
	assert(!set_vip_prio(&tasks[1], 1, true));
	inherit_vip_prio(p, &tasks[1]);
	assert(get_vip_prio(&tasks[1]) == 3);
	restore_vip_prio(&tasks[1]);
	assert(get_vip_prio(&tasks[1]) == 1);

	for (i = 3; i < OS4_TAGS; ++i)
		assert(!plat_sched_set_group_id(&tasks[i], 14));
	assert(!available);
	many.group = 7;
	many.pid[1] = OS4_TAGS + 1;
	assert(ACT(0x40447825U, &many) == -ENOSPC);
	assert(plat_sched_get_group_id(&tasks[1]) == 13);
	tasks[3].start_boottime++;
	forget_task(NULL, &tasks[3]);
	assert(available == 1 && !plat_sched_get_group_id(&tasks[3]));
	os4_reset(GROUP, 14);
	assert(available == OS4_TAGS - 3);
	assert(!ACT(0x40047807U, &group) && is_vip_task(p));
	assert(!plat_sched_get_group_id(p) && !os_cpu_get_group_prefer_util(p));
	assert(!ACT(0x40087802U, &one));
}

static void check_qos(void)
{
	struct qi_request q = { 0x26, 1 };
	struct binder_transaction a, b;
	struct task_struct *sender = current;
	struct os4_transfers full = {};
	unsigned int i;

	assert(qi_commands[0].cmd == 0x40087807U);
	assert(FBT(0x40087807U, &q) == 0 && changes == 1);
	assert(get_task_qos_lvl(sender) == 2 && get_proc_static_qos_lvl(&tasks[1]) == 6);
	q.value = 0x46;
	assert(FBT(0x40087807U, &q) == -EINVAL && changes == 1);
	q.value = 11;
	assert(FBT(0x40087807U, &q) == -EINVAL);
	assert(!kern_qi_set_qos(&tasks[1], 8));
	assert(!FBT(0xc0087808U, &q) && q.value == 8);
	assert(!FBT(0xc0087809U, &q) && q.value == 6);
	q.pid = 2;
	assert(FBT(0xc0087808U, &q) == -EINVAL);
	q.pid = 0;
	assert(FBT(0xc0087809U, &q) == -ESRCH);
	assert(FBT(0x4008780bU, &q) == -ENOTTY);
	sent(NULL, NULL, &a, NULL, false, true);
	assert(!transfers.count);
	assert(set_inherit("3", NULL) == -EINVAL);
	privileged = false;
	assert(inherit_store(NULL, NULL, "1", 1) == -EPERM);
	privileged = true;
	assert(inherit_store(NULL, NULL, "3", 1) == -EOPNOTSUPP);
	assert(inherit_store(NULL, NULL, "1\0x", 3) == -EINVAL);
	assert(inherit_store(NULL, NULL, "1\n", 2) == 2 && binder_inherit);
	sent(NULL, NULL, &a, NULL, true, false);
	assert(!transfers.count);
	sent(NULL, NULL, &a, NULL, false, true);
	current = &tasks[1];
	sent(NULL, NULL, &b, NULL, false, true);
	current = &tasks[2];
	received(NULL, &a, NULL, NULL, 0);
	assert(get_qos_lvl(current) == 6);
	received(NULL, &b, NULL, NULL, 0);
	assert(get_qos_lvl(current) == 8 && get_task_qos_lvl(current) == 1);
	current->start_boottime++;
	assert(!get_qos_lvl(current));
	current->start_boottime--;
	restored(NULL, &b, current);
	released(NULL, &b);
	assert(get_qos_lvl(current) == 6 && transfers.count == 1);
	released(NULL, &a);
	assert(!get_qos_lvl(current) && !transfers.count);
	current = sender;
	sent(NULL, NULL, &a, NULL, false, true);
	assert(!set_inherit("0", NULL) && !transfers.count);
	for (i = 1; i <= OS4_INFLIGHT; ++i)
		assert(os4_queue_transfer(&full, i, 7));
	assert(!os4_queue_transfer(&full, 999, 7));
	assert(os4_queue_transfer(&full, 1, 10) && full.count == OS4_INFLIGHT);
	assert(!os4_queue_transfer(&full, 2, 11) && full.count == OS4_INFLIGHT - 1);
}

static void check_boost(void)
{
	struct cpufreq_policy policy = { &active };
	struct kernel_param fps = { .arg = &flt_target_fps };
	struct kernel_param boost = { .arg = &frame_boost_enable };
	unsigned long freq = 0;
	bool update = false;

	assert(!enabled && !flt_target_fps && !io_enabled && !reclaim_enabled);
	map_frequency(NULL, 1, 1024, 1024, &freq, &policy, &update);
	assert(!freq && !update);
	assert(sched_store(NULL, NULL, "1", 1) == 1 && enabled);
	map_frequency(NULL, 1, 1024, 1024, &freq, &policy, &update);
	assert(freq == 512 && update && boosts == 1);
	assert(os4_freq_floor(100, 1024, 1024, 800, 768) == 800);
	assert(!os4_freq_floor(1024, 1024, 1024, 0, 768));
	assert(!os4_freq_floor(1, 1024, ULONG_MAX, 0, 768));
	assert(!os4_freq_floor(1, 0, 1024, 0, 768));
	assert(!game_control_ops.set("100", &fps));
	assert(!game_control_ops.set("1", &boost));
	account(NULL, current, 6000000, 0);
	clock_ns += 10000000;
	account(NULL, current, 3000000, 0);
	assert(windows == 1 && flt_render_load == 921 && os4_game_floor(13) == 921);
	map_frequency(NULL, 1, 1024, 1024, &freq, &policy, &update);
	assert(freq == 768);
	clock_ns += 10000000;
	assert(!os4_game_floor(13));
	mi_set_flt_target_delta(2000);
	account(NULL, current, UINT64_MAX, 0);
	assert(window.period == 20000000 && window.runtime == window.period);
	clock_ns += 40000000;
	account(NULL, current, 11, 0);
	assert(window.runtime == 11 && windows == 1);
	clock_ns += 20000000;
	account(NULL, current, UINT64_MAX, 0);
	assert(os4_game_floor(13) == 1024);
	assert(!game_control_ops.set("0", &boost));
	assert(!os4_game_floor(13) && !flt_render_load && !window.period && windows == 2);
}

static void check_io(void)
{
	struct request_queue q = {};
	cpumask_t allowed = { 7 };
	struct blk_mq_hw_ctx ctx = { .cpumask = &allowed };
	bool skip = false;
	char buf[4] = {};
	loff_t pos = 0;

	place_dispatch(NULL, 0, &ctx, 0, &skip);
	assert(!skip);
	privileged = false;
	assert(write_control(NULL, "1", 1, NULL) == -EPERM);
	privileged = true;
	assert(write_control(NULL, "1", 1, NULL) == 1);
	assert(read_control(NULL, buf, sizeof(buf), &pos) == 2 && !strcmp(buf, "1\n"));
	place_dispatch(NULL, 0, &ctx, 1, &skip);
	assert(!skip);
	task_context = false;
	place_dispatch(NULL, 0, &ctx, 0, &skip);
	assert(!skip);
	task_context = true;
	place_dispatch(NULL, 0, &ctx, 0, &skip);
	assert(skip && ctx.run_work.cpu == 2);
	place_requeue(NULL, &q, 0, &skip);
	assert(!q.requeue_work.cpu);
	skip = false;
	place_requeue(NULL, &q, 0, &skip);
	assert(skip && q.requeue_work.cpu == 3);
}

static struct mem_cgroup mem;
static void check_reclaim(void)
{
	current->memcg = &mem;
	assert(reclaim_set_cpus("7", NULL) == -EINVAL);
	assert(!reclaim_set_cpus("2", NULL));
	reclaim_exit(NULL, 0, 0);
	assert(!pending);
	assert(info_store(NULL, NULL, "enable 1", 8) == -EOPNOTSUPP);
	assert(info_store(NULL, NULL, "enable 2", 8) == 8 && reclaim_enabled);
	mem.root = true;
	reclaim_exit(NULL, 0, 0);
	assert(!pending && !mem.css.refs);
	mem.root = false;
	reclaim_exit(NULL, 1, 0);
	assert(!pending);
	fail_queue = true;
	reclaim_exit(NULL, 0, 0);
	assert(!pending && !mem.css.refs);
	fail_queue = false;
	reclaim_exit(NULL, 0, 0);
	reclaim_exit(NULL, 0, 0);
	assert(pending == &mem && mem.css.refs == 1 && worker_cpu == 2);
	flush_work(&refill);
	assert(!pending && !mem.css.refs && requests == 1 && pages_reclaimed == 7);
	reclaim_exit(NULL, 0, 0);
	assert(!pending);
	jiffies += HZ;
	reclaim_exit(NULL, 0, 0);
	assert(pending && mem.css.refs == 1);
	reclaim_stop();
	assert(!pending && !mem.css.refs && requests == 1 && !refill.queued);
}

int main(void)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(tasks); ++i) {
		tasks[i].pid = i + 1;
		tasks[i].mm = &tasks[i];
		tasks[i].group_leader = &tasks[i];
		tasks[i].start_boottime = i + 100;
	}
	tasks[1].group_leader = &tasks[0];
	current = &tasks[0];
	check_registration();
	check_groups();
	check_qos();
	check_boost();
	check_io();
	check_reclaim();
	priority_stop();
	game_stop();
	qs_stop();
	qi_stop();
	vip_stop();
	rtg_stop();
	platform_stop();
	perf_stop();
	assert(!rcu && !locks && !trace_active && !misc_active && !proc_active);
	assert(!published && !objects);
	assert(available == OS4_TAGS && !qi_events && syncs >= 7);
	for (i = 0; i < ARRAY_SIZE(tasks); ++i)
		assert(!tasks[i].refs);
	return 0;
}
