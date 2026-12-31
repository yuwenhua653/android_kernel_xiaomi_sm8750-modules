// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <time.h>

typedef unsigned long long u64;
typedef unsigned int u32;
typedef long long atomic64_t;
typedef time_t time64_t;
#define __user
#define __init
#define __exit
#define module_init(...)
#define module_exit(...)
#define module_param(...)
#define module_param_cb(...)
#define __MODULE_PARM_TYPE(...)
#define MODULE_LICENSE(...)
#define MODULE_DESCRIPTION(...)
#define MODULE_PARM_DESC(...)
#define EXPORT_SYMBOL_GPL(...)
#define U32_MAX UINT_MAX
#define ARRAY_SIZE(a) (sizeof(a) / sizeof(a[0]))
#define min(a,b) ((a) < (b) ? (a) : (b))
#define NSEC_PER_MSEC 1000000ULL
#define NSEC_PER_SEC 1000000000ULL
#define div_u64(x,y) ((x) / (y))
#define div64_u64(x,y) ((x) / (y))
#define DEFINE_MUTEX(name) int name
#define DEFINE_RAW_SPINLOCK(name) int name
#define mutex_lock(x) assert(!(*(x))++)
#define mutex_unlock(x) assert((*(x))-- == 1)
static void (*before_runtime_lock)(void);
static void take_runtime_lock(int *lock)
{
	void (*callback)(void) = before_runtime_lock;

	before_runtime_lock = NULL;
	if (callback)
		callback();
	mutex_lock(lock);
}
#define raw_spin_lock_irqsave(x,f) do { (f) = 0; take_runtime_lock(x); } while (0)
#define raw_spin_unlock_irqrestore(x,f) do { (void)(f); mutex_unlock(x); } while (0)
#define kernel_param_lock(x) ((void)0)
#define kernel_param_unlock(x) ((void)0)
#define spin_trylock(x) (!*(x) && ++*(x))
#define spin_unlock(x) mutex_unlock(x)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,y) ((x) = (y))
#define smp_load_acquire(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define smp_store_release(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define atomic64_read(x) (*(x))
#define atomic64_inc(x) (++*(x))
#define sysfs_emit(buf,...) snprintf(buf,4096,__VA_ARGS__)
#define sysfs_emit_at(buf,idx,...) snprintf((buf)+(idx),4096-(idx),__VA_ARGS__)
#define sysfs_streq(a,b) (!strcmp(a,b))
#define param_get_uint NULL
#define param_get_int NULL
struct kernel_param { void *arg; };
struct kernel_param_ops {
	int (*set)(const char *, const struct kernel_param *);
	int (*get)(char *, const struct kernel_param *);
};
static int kstrtoint(const char *s, int base, int *out)
{
	char *end;
	long val = strtol(s, &end, base);

	if (end == s || *end)
		return -EINVAL;
	if (val > INT_MAX || val < INT_MIN)
		return -ERANGE;
	*out = val;
	return 0;
}

static int kstrtouint(const char *s, int base, unsigned int *out)
{
	int value;
	int ret = kstrtoint(s, base, &value);

	if (ret || value < 0)
		return -EINVAL;
	*out = value;
	return 0;
}

#define control(cb,name,s) cb(s, &(struct kernel_param){ .arg = &(name) })
static u64 now_ns;
#define ktime_get_ns() now_ns
#define ktime_get_real_seconds() ((time_t)0)
#define TASK_COMM_LEN 16
#define PF_KTHREAD 2
#define TF_ONE_WAY 1
#define SCHED_FIFO 1
#define SCHED_RR 2
#define SCHED_NORMAL 0
#define MAX_RT_PRIO 100
#define NICE_TO_PRIO(n) (120+(n))
struct task_struct {
	int flags, pid, alloc_lock;
	u32 uid, cpu;
	char comm[TASK_COMM_LEN];
	struct { u64 sum_exec_runtime; } se;
};
static struct task_struct tasks[4], *current = tasks;
#define task_cpu(t) ((t)->cpu)
#define task_uid(t) ((t)->uid)
#define task_pid_vnr(t) ((t)->pid)
#define current_uid() task_uid(current)
#define __kuid_val(v) (v)
#define get_task_comm(c,p) memcpy(c,(p)->comm,TASK_COMM_LEN)
#define rcu_read_lock()
#define rcu_read_unlock()
#define for_each_process(t) for ((t) = tasks; (t) < tasks + 3; (t)++)
#define for_each_thread(p,t) for ((t) = (p); (t) < tasks + 4; (t)++)
struct binder_proc;
struct binder_thread;
struct binder_node { int debug_id; bool inherit_rt; };
struct binder_buffer { struct binder_node *target_node; };
struct binder_transaction_data { unsigned int flags; };
struct binder_transaction {
	struct binder_buffer *buffer;
	int flags;
	bool set_priority_called;
	struct { int sched_policy, prio; } priority;
};
static int hooks, failed_hook, syncs;
static int add_hook(int id)
{
	assert(!(hooks & id));
	if (failed_hook == id)
		return -ENOMEM;
	hooks |= id;
	return 0;
}

static void del_hook(int id)
{
	assert(hooks & id);
	hooks &= ~id;
}

#define tracepoint_synchronize_unregister() (++syncs)
#define register_trace_sched_stat_runtime(...) add_hook(1)
#define unregister_trace_sched_stat_runtime(...) del_hook(1)
#define register_trace_android_vh_binder_trans(...) add_hook(2)
#define unregister_trace_android_vh_binder_trans(...) del_hook(2)
#define register_trace_android_vh_binder_transaction_init(...) add_hook(4)
#define unregister_trace_android_vh_binder_transaction_init(...) del_hook(4)
#define register_trace_android_vh_binder_set_priority(...) add_hook(8)
#define unregister_trace_android_vh_binder_set_priority(...) del_hook(8)
#define register_trace_android_vh_binder_proc_transaction(...) add_hook(16)
#define unregister_trace_android_vh_binder_proc_transaction(...) del_hook(16)
#define register_trace_sched_switch(...) add_hook(32)
#define unregister_trace_sched_switch(...) del_hook(32)
#define register_trace_sched_stat_wait(...) add_hook(64)
#define unregister_trace_sched_stat_wait(...) del_hook(64)
#define nr_cpu_ids 8
#define FREQ_QOS_MIN 1
static unsigned long jiffies;
#define time_before(a,b) ((long)((a)-(b)) < 0)
#define msecs_to_jiffies(x) (x)
struct work_struct { int unused; };
struct delayed_work { void (*fn)(struct work_struct *); bool pending; unsigned int wait; };
#define DECLARE_DELAYED_WORK(name,cb) struct delayed_work name = { .fn = cb }
#define cancel_delayed_work_sync(w) ((w)->pending = false)
static bool fail_timer, offline;
static int fail_qos, refs, votes;
static bool schedule_delayed_work(struct delayed_work *w, unsigned int wait)
{
	if (w->pending || fail_timer)
		return false;
	w->pending = true;
	w->wait = wait;
	return true;
}

struct freq_qos_request { bool active; };
struct cpufreq_policy {
	struct { u32 min_freq, max_freq; } cpuinfo;
	u32 max;
	int constraints;
};
static struct cpufreq_policy policy = { {300000, 4000000}, 3000000 };
static struct cpufreq_policy *cpufreq_cpu_get(unsigned int cpu)
{
	if (offline)
		return NULL;
	assert(!refs++);
	return &policy;
}

static void cpufreq_cpu_put(struct cpufreq_policy *p) { assert(p == &policy && refs-- == 1); }
static int freq_qos_add_request(int *v, struct freq_qos_request *q, int type, int floor)
{
	assert(!q->active && refs && type == FREQ_QOS_MIN);
	if (fail_qos)
		return fail_qos;
	*v = floor;
	q->active = true;
	votes++;
	return 1;
}

static int freq_qos_remove_request(struct freq_qos_request *q)
{
	assert(q->active && votes-- == 1);
	q->active = false;
	return 1;
}

struct inode { void *data; };
struct file { struct inode inode; };
#define pde_data(i) ((i)->data)
#define file_inode(f) (&(f)->inode)
struct seq_file { void *private; char buf[4096]; size_t len; };
#define seq_printf(q,...) ((q)->len += snprintf((q)->buf+(q)->len,sizeof((q)->buf)-(q)->len,__VA_ARGS__))
#define seq_puts(q,s) seq_printf(q,"%s",s)
#define rtc_time tm
#define rtc_time64_to_tm(v,t) gmtime_r(&(v),t)
#define single_open(...) 0
#define seq_read 1
#define seq_lseek 2
#define single_release 3
struct proc_ops {
	int (*proc_open)(struct inode *, struct file *);
	ssize_t (*proc_write)(struct file *, const char *, size_t, loff_t *);
	int proc_read, proc_lseek, proc_release;
};
struct kobject { int unused; };
struct attribute { int unused; };
struct attribute_group { struct attribute **attrs; };
struct kobj_attribute { struct attribute attr; };
#define __ATTR(...) {}
static unsigned int proc_calls, fail_proc, live_procs, live_kobjs;
static bool fail_group, fail_kobj;
struct proc_dir_entry { int live; };
static struct proc_dir_entry nodes[6];
static struct proc_dir_entry *create_entry(void)
{
	if (++proc_calls == fail_proc)
		return NULL;
	assert(proc_calls <= ARRAY_SIZE(nodes) && !nodes[proc_calls-1].live);
	nodes[proc_calls-1].live = 1;
	live_procs++;
	return &nodes[proc_calls-1];
}

#define proc_create_single_data(...) create_entry()
#define proc_create_data(...) create_entry()
static void proc_remove(struct proc_dir_entry *p)
{
	if (p) {
		assert(p->live-- == 1);
		live_procs--;
	}
}

static struct kobject object;
#define kobject_create_and_add(...) (fail_kobj ? NULL : (live_kobjs++, &object))
#define kobject_put(k) assert(live_kobjs-- == 1)
#define sysfs_create_group(...) (fail_group ? -ENOMEM : 0)
#define sysfs_remove_group(...)
#define IS_ERR(x) (!(x))
#define PTR_ERR(x) (-EFAULT)
static int allocations;
static void kfree(char *s)
{
	if (s) {
		assert(allocations-- > 0);
		free(s);
	}
}

static char *memdup_user_nul(const char *text, size_t n)
{
	char *buf;

	if (!text)
		return NULL;
	buf = malloc(n+1);
	assert(buf);
	memcpy(buf, text, n);
	buf[n] = 0;
	allocations++;
	return buf;
}

/* INSERT PRODUCTION */
static void start_tracking(void)
{
	assert(!tracking_init() && !hooks);
	assert(!set_uid("10123", NULL) && hooks == 1);
	current->uid = 10123;
	current->cpu = 7;
	now_ns = NSEC_PER_SEC;
}

static void uid_case(void)
{
	struct annibale_runtime snap;
	char buf[4096];

	assert(!tracking_init() && !hooks);
	assert(set_uid("x", NULL) == -EINVAL && set_uid("-2", NULL) == -ERANGE);
	failed_hook = 1;
	assert(set_uid("10123", NULL) == -ENOMEM && !hooks);
	failed_hook = 0;
	assert(!set_uid("10123", NULL));
	account_runtime(NULL, current, 4, 0);
	current->uid = 10123;
	current->flags = PF_KTHREAD;
	account_runtime(NULL, current, 5, 0);
	current->flags = 0;
	current->cpu = 8;
	account_runtime(NULL, current, 6, 0);
	current->cpu = 7;
	account_runtime(NULL, current, 7, 0);
	assert(!annibale_pkg_snapshot(&snap) && !snap.cpu_ns[0] && snap.cpu_ns[7] == 7);
	assert(get_runtime(buf, NULL) > 0 && strstr(buf, "uid=10123"));
	assert(!set_uid("10123", NULL) && !runtime_data.cpu_ns[7]);
	assert(runtime_data.generation != snap.generation);
	assert(!set_uid("-1", NULL) && syncs == 1);
	assert(annibale_pkg_snapshot(&snap) == -ENODATA);
	tracking_exit();
}

static void load_case(void)
{
	struct annibale_runtime a = {}, b = {};
	struct annibale_frame f;
	int i;

	assert(frame_delta(&a, &b, &f) == -EAGAIN);
	b.time_ns = NSEC_PER_MSEC-1;
	assert(frame_delta(&a, &b, &f) == -EAGAIN);
	b.time_ns = NSEC_PER_SEC;
	for (i = 0; i < ANNIBALE_CPUS; i++)
		b.cpu_ns[i] = UINT64_MAX;
	assert(!frame_delta(&a, &b, &f) && !f.cpu);
	assert(f.total_permille == 8000 && f.peak_permille == 1000);
	b.time_ns++;
	assert(frame_delta(&a, &b, &f) == -EAGAIN);
	b.time_ns--;
	a.cpu_ns[5] = 1;
	b.cpu_ns[5] = 0;
	assert(frame_delta(&a, &b, &f) == -EAGAIN);
	assert(annibale_sample_frame(NULL, &f) == -EINVAL);
}

#define boost_control_set(n,s) control(set_boost_control,n,s)
#define frame_control_set(n,s) control(set_frame_control,n,s)
#define binder_control_set(n,s) control(set_binder_control,n,s)

static void allow_boost(void)
{
	assert(!boost_control_set(mi_fboost_enable, "1"));
	assert(!boost_control_set(floor_khz, "1200000"));
}

static void emit_frame(unsigned int ms, unsigned int busy)
{
	now_ns += ms * NSEC_PER_MSEC;
	account_runtime(NULL, current, busy * NSEC_PER_MSEC, 0);
	assert(!frame_end("1", NULL));
}

/* Run these while the old sample is between its UID check and lock acquisition. */
static void restart_window(void)
{
	assert(!set_uid("10123", NULL));
	assert(!frame_end("1", NULL) && !frame_count);
}

static void switch_back(void)
{
	assert(!set_uid("10124", NULL));
	restart_window();
}

static void epoch_case(void)
{
	void (*const reset[])(void) = { restart_window, switch_back };
	unsigned int i;

	start_tracking();
	assert(!frames_init());
	allow_boost();
	assert(!frame_control_set(frame_boost_enable, "1"));
	/* Exercise the full 64-bit epoch even on the normal accounting path. */
	runtime_data.generation = (1ULL << 32) + 2;
	for (i = 0; i < ARRAY_SIZE(reset); i++) {
		u64 old = runtime_data.generation;

		before_runtime_lock = reset[i];
		account_runtime(NULL, current, 19 * NSEC_PER_MSEC, 0);
		assert(!before_runtime_lock && runtime_data.generation == old + i + 1);
		assert(!runtime_data.cpu_ns[7] && last_boundary.generation == runtime_data.generation);
		emit_frame(20, 1);
		assert(frame_count == 1 && history[0].late && !history[0].requested);
		assert(history[0].sample.runtime_ns == NSEC_PER_MSEC);
		assert(history[0].sample.peak_permille == 50 && !votes);
	}
	/* A real busy frame in the current window must still reach metis. */
	emit_frame(20, 19);
	assert(history[1].requested && !history[1].result && votes == 1);
	frames_exit();
	metis_exit();
	tracking_exit();
}

static void frame_case(void)
{
	char buf[4096];
	unsigned int i;

	assert(frame_end("1", NULL) == -EINVAL);
	assert(!frames_init() && frame_end("x", NULL) == -EINVAL);
	assert(frame_end("1", NULL) == -ENODATA);
	start_tracking();
	assert(frame_control_set(flt_target_fps, "241") == -ERANGE);
	assert(frame_control_set(migt_thresh, "0") == -ERANGE);
	assert(frame_control_set(frame_boost_enable, "2") == -ERANGE);
	allow_boost();
	emit_frame(20, 20);
	emit_frame(20, 20);
	assert(!votes && frame_count == 1 && history[0].late);
	assert(!frame_control_set(frame_boost_enable, "1") && !frame_count);
	emit_frame(20, 20);
	emit_frame(10, 10);
	emit_frame(20, 8);
	emit_frame(90, 90);
	assert(!votes && frame_count == 3);
	emit_frame(20, 19);
	assert(votes == 1 && refs == 1 && floor_expiry.pending && floor_expiry.wait == 8);
	assert(history[3].requested && !history[3].result && history[3].sample.cpu == 7);
	assert(policy.constraints == 1200000);
	emit_frame(20, 19);
	assert(history[4].result == -EBUSY && votes == 1);
	floor_expiry.pending = false;
	floor_expiry.fn(NULL);
	assert(!votes && !refs);
	for (i = 0; i < 20; i++)
		emit_frame(10, 1);
	assert(frame_count == FRAME_HISTORY && read_frames(buf, NULL) > 0);
	assert(strstr(buf, "10000000 1000000 7 100 100 0 0 0"));
	assert(!set_uid("10124", NULL));
	assert(read_frames(buf, NULL) > 0 && !strcmp(buf, "inactive\n"));
	emit_frame(20, 19);
	assert(!frame_count && !votes);
	frames_exit();
	metis_exit();
	tracking_exit();
}

static void qos_case(void)
{
	u64 gen;

	start_tracking();
	gen = runtime_data.generation;
	assert(annibale_request_boost(gen, 0) == -EACCES);
	assert(boost_control_set(mi_boost_duration, "51") == -ERANGE);
	assert(boost_control_set(mi_fboost_enable, "2") == -ERANGE);
	allow_boost();
	assert(annibale_request_boost(gen, 8) == -EINVAL);
	assert(annibale_request_boost(gen+1, 1) == -ESTALE);
	offline = true;
	assert(annibale_request_boost(gen, 1) == -ENODEV);
	offline = false;
	policy.max = 900000;
	assert(annibale_request_boost(gen, 1) == -ERANGE);
	policy.max = 2000000;
	fail_qos = -ENOMEM;
	assert(annibale_request_boost(gen, 1) == -ENOMEM && !refs);
	fail_qos = 0;
	fail_timer = true;
	assert(annibale_request_boost(gen, 1) == -EBUSY && !votes && !refs);
	fail_timer = false;
	assert(!annibale_request_boost(gen, 1));
	assert(boost_control_set(floor_khz, "1400000") == -EBUSY);
	assert(!boost_control_set(mi_fboost_enable, "0") && !votes && !floor_expiry.pending);
	allow_boost();
	assert(annibale_request_boost(gen, 1) == -EBUSY);
	jiffies += 100;
	assert(!annibale_request_boost(gen, 1));
	metis_exit();
	tracking_exit();
}

static void hooks_case(void)
{
	assert(!binder_prio_init() && !hooks);
	for (failed_hook = 2; failed_hook <= 16; failed_hook *= 2)
		assert(binder_control_set(prio_debug, "1") == -ENOMEM && !hooks && !prio_debug);
	assert(syncs == 3);
	assert(!binder_control_set(prio_debug, "1") && hooks == 30);
	assert(!binder_control_set(fallback_nice, "-2"));
	assert(!binder_control_set(prio_debug, "0") && hooks == 30);
	assert(!binder_control_set(fallback_nice, "0") && !hooks);
	binder_prio_exit();
}

static void priority_case(void)
{
	struct binder_node node = { .debug_id = 5 };
	struct binder_buffer buffer = { .target_node = &node };
	struct binder_transaction t = { .buffer = &buffer, .priority = { SCHED_FIFO, 23 } };
	struct binder_transaction_data tr = { .flags = TF_ONE_WAY };
	struct task_struct dest = { .comm = "surfaceflinger", .uid = 1003 };
	char buf[4096];

	current->uid = 1000;
	assert(!binder_control_set(prio_debug, "1") && !hooks);
	assert(!binder_prio_init() && hooks == 30);
	count_submission(NULL, NULL, NULL, NULL, &tr);
	count_allocation(NULL, &t);
	count_priority(NULL, &t, &dest);
	assert(get_binder_counts(buf, NULL) > 0 && strstr(buf, "oneway=1 allocated=1 applied=1"));
#define TRY_ROUTE() route_priority(NULL, current, &dest, NULL, 5, &t, false)
	TRY_ROUTE();
	assert(eligible == 1 && !adjusted && t.priority.prio == 23);
	assert(binder_control_set(fallback_nice, "-5") == -ERANGE);
	assert(!binder_control_set(fallback_nice, "-3"));
	current->uid = 10000;
	TRY_ROUTE();
	current->uid = 1000;
	dest.uid = 10000;
	TRY_ROUTE();
	dest.uid = 1003;
	dest.alloc_lock = 1;
	TRY_ROUTE();
	dest.alloc_lock = 0;
	node.inherit_rt = true;
	TRY_ROUTE();
	node.inherit_rt = false;
	t.flags = TF_ONE_WAY;
	TRY_ROUTE();
	t.flags = 0;
	t.set_priority_called = true;
	TRY_ROUTE();
	t.set_priority_called = false;
	assert(!adjusted && t.priority.prio == 23 && t.priority.sched_policy == SCHED_FIFO);
	TRY_ROUTE();
	assert(adjusted == 1 && t.priority.sched_policy == SCHED_NORMAL && t.priority.prio == 117);
	binder_prio_exit();
}

static void logs_case(void)
{
	struct file file = {};
	struct seq_file seq = {};
	struct perf_event_line lines[2] = {};
	struct perf_log log = { lines, 2, 6 };

	seq.private = file.inode.data = &log;
	assert(log_write(&file, "a\nb", 3, NULL) == -EINVAL);
	assert(log_write(&file, "a\0b", 3, NULL) == -EINVAL);
	assert(log_write(&file, "\n", 1, NULL) == -EINVAL);
	assert(log_write(&file, NULL, 1, NULL) == -EFAULT);
	assert(log_write(&file, "toolong", 7, NULL) == -EINVAL);
	assert(log_write(&file, "first", 5, NULL) == 5);
	assert(log_write(&file, "second", 6, NULL) == 6);
	assert(log_write(&file, "third\n", 6, NULL) == 6);
	assert(!log_show(&seq, NULL) && !strstr(seq.buf, "first"));
	assert(strstr(seq.buf, "second") && strstr(seq.buf, "third"));
	assert(strstr(seq.buf, "second") < strstr(seq.buf, "third"));
	log.merge = true;
	assert(log_write(&file, "third", 5, NULL) == 5 && lines[0].count == 2);
	lines[0].count = U32_MAX;
	assert(log_write(&file, "third", 5, NULL) == 5 && lines[0].count == U32_MAX);
	clear_records(&log);
}

static void reset_services(void)
{
	unsigned int i;

	assert(!live_procs && !live_kobjs);
	proc_calls = 0;
	sched_assi = NULL;
	records_entry = exceptions_entry = NULL;
	for (i = 0; i < ARRAY_SIZE(pid_nodes); i++)
		pid_nodes[i].entry = NULL;
}

static void services_case(void)
{
	struct seq_file seq = { .private = "RenderEngine" };

	assert(!helper_init() && !live_procs);
	services = true;
	for (fail_proc = 1; fail_proc <= 6; fail_proc++) {
		assert(helper_init() == -ENOMEM);
		reset_services();
	}
	fail_kobj = true;
	assert(helper_init() == -ENOMEM);
	reset_services();
	fail_kobj = false;
	fail_group = true;
	assert(helper_init() == -ENOMEM);
	reset_services();
	fail_group = false;
	assert(!helper_init() && live_procs == 6 && live_kobjs == 1);
	strcpy(tasks[2].comm, "surfaceflinger");
	strcpy(tasks[3].comm, "RenderEngine");
	tasks[3].pid = 77;
	assert(!service_pid_show(&seq, NULL) && !strcmp(seq.buf, "0\n"));
	tasks[2].uid = 1003;
	seq.len = 0;
	assert(!service_pid_show(&seq, NULL) && !strcmp(seq.buf, "77\n"));
	helper_exit();
}

static void timing_case(void)
{
	struct task_struct one = { .pid = 11 }, two = { .pid = 12 };

	assert(configure_limit(&waiting_ms, 0) == -ERANGE);
	failed_hook = 32;
	assert(configure_limit(&running_ms, 1) == -ENOMEM && running_ms == DISABLED_MS);
	failed_hook = 0;
	assert(limit_store(NULL, &run_attr, "4", 1) == 1);
	assert(limit_store(NULL, &wait_attr, "3", 1) == 1 && hooks == 96);
	count_wait(NULL, &one, 2999999);
	count_wait(NULL, &two, 3000000);
	count_slice(NULL, false, &one, &two, 0);
	two.se.sum_exec_runtime = 4000000;
	count_slice(NULL, false, &two, &one, 0);
	one.se.sum_exec_runtime = 3999999;
	count_slice(NULL, false, &one, &two, 0);
	assert(long_slices == 1 && long_waits == 1);
	assert(!configure_limit(&running_ms, DISABLED_MS) && !slices[0].pid);
	assert(!configure_limit(&waiting_ms, DISABLED_MS));
}

int main(int argc, char **argv)
{
	assert(argc == 2);
#define RUN(name) if (!strcmp(argv[1], #name)) name##_case(); else
	RUN(uid)
	RUN(epoch)
	RUN(load)
	RUN(frame)
	RUN(qos)
	RUN(hooks)
	RUN(priority)
	RUN(logs)
	RUN(services)
	RUN(timing)
	assert(0);
	assert(!hooks && !allocations && !live_procs && !live_kobjs);
	assert(!refs && !votes && !floor_expiry.pending);
	return 0;
}
