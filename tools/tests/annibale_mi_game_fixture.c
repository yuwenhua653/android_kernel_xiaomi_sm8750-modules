// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the real mi_game callbacks. Pause a trace after its group lookup
 * so the control thread can change policy or unregister a live callback.
 */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t u32;
typedef uint64_t u64;
struct task_struct { unsigned int group; };
struct cpumask;
struct notifier_block;
#define __init
#define __exit
#define __user
#define MODULE_LICENSE(...)
#define MODULE_DESCRIPTION(...)
#define MODULE_PARM_DESC(...)
#define EXPORT_SYMBOL_GPL(...)
#define module_init(...)
#define module_exit(...)
#define module_param(name, type, mode) _Static_assert(mode == 0444, "read-only")
#define module_param_cb(name, handlers, ptr, mode) \
	static const struct kernel_param kp_##name = { handlers, ptr, mode }
#define __MODULE_PARM_TYPE(name, type) _Static_assert(!__builtin_strcmp(type, "uint"), "uint")
#define READ_ONCE(x) __atomic_load_n(&(x), __ATOMIC_RELAXED)
#define WRITE_ONCE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELAXED)
#define smp_load_acquire(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define smp_store_release(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define DEFINE_RAW_SPINLOCK(x) pthread_mutex_t x = PTHREAD_MUTEX_INITIALIZER
#define raw_spin_lock_irqsave(x, flags) do { (flags) = 1; assert(!pthread_mutex_lock(x)); } while (0)
#define raw_spin_unlock_irqrestore(x, flags) assert((flags) && !pthread_mutex_unlock(x))

struct kernel_param {
	const struct kernel_param_ops *ops;
	void *arg;
	unsigned int mode;
};
struct kernel_param_ops {
	int (*set)(const char *, const struct kernel_param *);
	int (*get)(char *, const struct kernel_param *);
};
static int set_uint(const char *val, const struct kernel_param *kp)
{
	char *end;
	unsigned long n;

	errno = 0;
	n = strtoul(val, &end, 0);
	if (*val == '-' || end == val || (*end && strcmp(end, "\n")))
		return -EINVAL;
	if (errno || n > UINT_MAX)
		return -ERANGE;
	*(unsigned int *)kp->arg = n;
	return 0;
}
static int get_uint(char *buf, const struct kernel_param *kp)
{
	return sprintf(buf, "%u\n", *(unsigned int *)kp->arg);
}
static const struct kernel_param_ops param_ops_uint = { set_uint, get_uint };
#define SET(name, value) kp_##name.ops->set(value, &kp_##name)

static u64 now_ns, deadline;
static unsigned int floor_group, floor_value, hints, syncs;
static struct task_struct task = { 13 };
static bool fail_registration, paused;
static _Thread_local bool pause_lookup;
static pthread_t sampler;
static pthread_barrier_t gate;
static void (*probe)(void *, struct task_struct *, u64, u64);

static u64 ktime_get_ns(void)
{
	return now_ns;
}

static int register_trace_sched_stat_runtime(typeof(probe) cb, void *data)
{
	assert(!probe && !data);
	if (fail_registration)
		return -ENODEV;
	probe = cb;
	cb(NULL, &task, 1, 0); /* Probe visible before registration returns. */
	return 0;
}

static void unregister_trace_sched_stat_runtime(typeof(probe) cb, void *data)
{
	assert(cb == probe && !data && !floor_value && !deadline);
	cb(NULL, &task, 1, 0); /* A new invocation between reset and detachment. */
	probe = NULL;
}

static void barrier(void)
{
	int ret = pthread_barrier_wait(&gate);

	assert(!ret || ret == PTHREAD_BARRIER_SERIAL_THREAD);
}

static void drain(void)
{
	assert(paused);
	barrier();
	assert(!pthread_join(sampler, NULL));
	paused = false;
}

static void tracepoint_synchronize_unregister(void)
{
	assert(!probe);
	drain();
	syncs++;
}

unsigned int plat_sched_get_group_id(struct task_struct *p)
{
	return p->group;
}

bool is_vip_task(struct task_struct *p)
{
	if (pause_lookup) {
		barrier();
		barrier();
	}
	return true;
}

void os4_game_hint(unsigned int group, unsigned int floor, u64 expires)
{
	assert(probe); /* Neither parameter parsing nor post-unregister may publish. */
	hints++;
	floor_group = group;
	floor_value = floor;
	deadline = expires;
}

#include "mi_game.c"

static void *sample(void *arg)
{
	pause_lookup = paused;
	probe(NULL, &task, 10000000, 0);
	return NULL;
}

static void pause_sample(void)
{
	paused = true;
	assert(!pthread_create(&sampler, NULL, sample, NULL));
	barrier();
}

static void check_clear(unsigned long count)
{
	assert(!floor_group && !floor_value && !deadline && !flt_render_load);
	assert(!window.start && !window.period && !window.runtime && !window.group);
	assert(!window.load && windows == count);
}

static void boost(void)
{
	probe(NULL, &task, 6000000, 0);
	now_ns += 10000000;
	probe(NULL, &task, 3000000, 0);
	assert(floor_group == task.group && floor_value == 921 && flt_render_load == 921);
	assert(deadline == now_ns + 10000000);
}

int main(void)
{
	char buf[16];
	unsigned int before;

	assert(!pthread_barrier_init(&gate, NULL, 2));
	assert(!flt_target_fps && !frame_boost_enable && game_group == 13);
	assert(kp_flt_target_fps.mode == 0644 && kp_frame_boost_enable.mode == 0644);
	assert(kp_game_group.mode == 0600);
	assert(!SET(flt_target_fps, "240") && !SET(flt_target_fps, "0x64\n"));
	assert(!SET(game_group, "19") && !SET(game_group, "13"));
	assert(!SET(frame_boost_enable, "1"));
	assert(kp_flt_target_fps.ops->get(buf, &kp_flt_target_fps) == 4);
	assert(!strcmp(buf, "100\n"));
	fail_registration = true;
	assert(game_start() == -ENODEV && !hints && !probe);
	fail_registration = false;
	assert(!game_start() && !hints && probe);
	check_clear(0);
	boost();
	before = hints;
	assert(SET(flt_target_fps, "241") == -ERANGE);
	assert(SET(game_group, "20") == -ERANGE);
	assert(SET(frame_boost_enable, "2") == -ERANGE);
	assert(SET(game_group, "-1") == -EINVAL);
	assert(SET(flt_target_fps, "1x") == -EINVAL);
	assert(SET(flt_target_fps, "4294967296") == -ERANGE);
	mi_set_flt_target_delta(-1);
	mi_set_flt_target_delta(10001);
	assert(!SET(flt_target_fps, "100") && !SET(frame_boost_enable, "1"));
	assert(!SET(game_group, "13") && !target_delta);
	assert(hints == before && floor_value == 921 && flt_render_load == 921);

	assert(!SET(frame_boost_enable, "0"));
	check_clear(1);
	assert(!SET(frame_boost_enable, "1"));
	boost();
	assert(!SET(game_group, "0"));
	sample(NULL);
	check_clear(2);
	assert(!SET(game_group, "13"));
	boost();
	assert(!SET(game_group, "14"));
	sample(NULL);
	check_clear(3);
	task.group = 14;
	boost();
	assert(!SET(flt_target_fps, "120"));
	check_clear(4);
	assert(!SET(flt_target_fps, "100"));
	boost();
	mi_set_flt_target_delta(10000);
	check_clear(5);
	sample(NULL);
	assert(window.period == 100000000);
	mi_set_flt_target_delta(0);
	check_clear(5);

	boost();
	pause_sample();
	assert(!SET(flt_target_fps, "0"));
	check_clear(6);
	assert(!SET(flt_target_fps, "100"));
	drain(); /* An old callback must not seed a new window even after re-enable. */
	check_clear(6);
	boost();
	pause_sample();
	assert(!SET(game_group, "13") && !SET(game_group, "14"));
	drain();
	check_clear(7);
	boost();
	pause_sample();
	before = hints;
	game_stop(); /* The held callback runs to completion during trace synchronization. */
	assert(syncs == 1 && !paused && !probe && hints == before + 1);
	check_clear(8);
	assert(!pthread_barrier_destroy(&gate));
	return 0;
}
