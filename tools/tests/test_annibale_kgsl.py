# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the KGSL lifecycle with fault injection and a concurrent touch."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2] / 'qcom/opensource/graphics-kernel'


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}', start) + 2]


def unit():
    power = (ROOT / 'kgsl_pwrscale.c').read_text()
    core = (ROOT / 'kgsl.c').read_text()
    adreno = (ROOT / 'adreno.c').read_text()
    header = (ROOT / 'kgsl_pwrscale.h').read_text()
    return '\n'.join((
        SUPPORT,
        function(header, 'struct kgsl_pwrscale {') + ';',
        DEVICES,
        function(power, 'void kgsl_pwrscale_sleep('),
        function(power, 'void kgsl_pwrscale_wake('),
        function(power, 'void kgsl_pwrscale_update('),
        function(power, 'void kgsl_pwrscale_disable('),
        function(power, 'void kgsl_pwrscale_enable('),
        function(power, 'static int kgsl_devfreq_target('),
        function(power, 'static int kgsl_devfreq_get_cur_freq('),
        function(power, 'static void do_devfreq_suspend(struct work_struct *work)\n{'),
        function(power, 'static void do_devfreq_resume(struct work_struct *work)\n{'),
        function(power, 'static void do_devfreq_notify(struct kthread_work *work)\n{'),
        QUEUES,
        function(power, 'int kgsl_pwrscale_init('),
        function(power, 'void kgsl_pwrscale_close('),
        INPUT,
        function(core, 'void kgsl_device_platform_remove('),
        function(adreno, 'void adreno_touch_wake('),
        function(adreno, 'static void adreno_unbind(struct device *dev)\n{'),
        TESTS,
    ))


SUPPORT = r"""
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

typedef unsigned int u32;
typedef long ktime_t;
#define KGSL_MAX_PWRLEVELS 32
#define KGSL_GOVERNOR_CALL_INTERVAL 10000
#define KGSL_STATE_SLUMBER 128
#define CONFIG_INPUT 1
#define ERR_PTR(v) ((void *)(intptr_t)(v))
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) > (uintptr_t)-4096)
#define IS_ERR_OR_NULL(p) (!(p) || IS_ERR(p))
#define WRITE_ONCE(p,v) __atomic_store_n(&(p), (v), __ATOMIC_RELEASE)
#define READ_ONCE(p) __atomic_load_n(&(p), __ATOMIC_ACQUIRE)
#define smp_load_acquire(p) READ_ONCE(*(p))
#define container_of(p,t,m) ((t *)((char *)(p) - offsetof(t, m)))
#define WARN_ON(p) (p)
#define dev_err(...) ((void)0)
#define dev_warn(...) ((void)0)
#define lockdep_assert_held(p) assert(mutex_is_locked(p))
#define mutex_is_locked(p) (*(p) == 1)
static void mutex_lock(int *p) { assert(!*p); *p = 1; }
static void mutex_unlock(int *p) { assert(*p == 1); *p = 0; }
static long now;
static long ktime_get(void) { return now += 20000; }
#define ktime_add_us(t,n) ((t)+(n))
#define ktime_compare(a,b) ((a)-(b))

struct work_struct { void (*fn)(struct work_struct *); bool pending; };
struct kthread_work { void (*fn)(struct kthread_work *); bool pending; };
struct kthread_worker { int task; };
struct workqueue_struct { int id; };
struct device { int kobj; void *data; };
struct platform_device { struct device dev; };
struct devfreq { struct device dev; int lock; bool live; };
struct kgsl_power_stats { unsigned long busy_time; };
struct msm_adreno_extended_profile {
    void *private_data;
    struct {
        void *target, *get_dev_status, *get_cur_freq;
        unsigned long initial_freq, polling_ms, max_state, *freq_table;
    } profile;
};
struct msm_busmon_extended_profile { int flag; };
static struct {
    bool disable_busy_time_burst, ctxt_aware_enable;
    struct { int ctxt_aware_target_pwrlevel, ctxt_aware_busy_penalty; } bin;
    struct { int num, width, max; void *ib_kbps; bool floating; } bus;
} adreno_tz_data;
"""

DEVICES = r"""
struct kgsl_pwrctrl {
    struct { unsigned int gpu_freq; } pwrlevels[2];
    int active_pwrlevel, default_pwrlevel, num_pwrlevels, bus_width, ddr_table_count;
    void *ddr_table;
    bool bus_control, wake_on_touch;
};
struct kgsl_device {
    int mutex, state, num_l3_pwrlevels, nh;
    struct kgsl_pwrctrl pwrctrl;
    struct kgsl_pwrscale pwrscale;
    struct device *dev;
    struct platform_device *pdev;
    struct table *ftbl;
    bool pdev_loaded;
    int idle_timer, work_period_timer;
    struct work_struct idle_check_ws, work_period_ws;
};
struct table { void (*power_stats)(struct kgsl_device *, struct kgsl_power_stats *); };
static struct kgsl_device gpu;
static struct platform_device platform;
static struct devfreq main_df, bus;
static struct workqueue_struct queue;
static struct kthread_worker worker;
static int fail, live_q, live_worker, tz, link_owned, queued, updates, changes, last_xstats;
static bool use_bus;
static void stats(struct kgsl_device *d, struct kgsl_power_stats *s) { assert(!d->pwrscale.closing); }
static struct table ftbl = { stats };
#define dev_get_drvdata(d) ((d)->data)
#define kgsl_pwrctrl_active_freq(p) (p)->pwrlevels[(p)->active_pwrlevel].gpu_freq
#define kgsl_pwrctrl_pwrlevel_change(d,n) (++changes)
#define kgsl_devfreq_get_dev_status NULL
#define pwrscale_of_ca_aware(d) ((void)0)
#define of_property_read_bool(...) false
#define kgsl_of_property_read_ddrtype(...) 1
#define INIT_WORK(w,f) ((w)->fn = (f))
#define kthread_init_work(w,f) INIT_WORK(w,f)
#define sched_set_fifo(t) ((void)0)
#define devfreq_gpubw_exit() assert(!bus.live)
#define dev_pm_opp_remove_all_dynamic(d) assert(!bus.live)
#define device_unregister(d) assert(!bus.live)
static void queue_work(struct workqueue_struct *q, struct work_struct *w)
{
    assert(q == &queue && live_q && !gpu.pwrscale.closing && w->fn);
    w->pending = true;
    queued++;
}
static void kthread_queue_work(struct kthread_worker *k, struct kthread_work *w)
{
    assert(k == &worker && live_worker && !gpu.pwrscale.closing && w->fn);
    w->pending = true;
    queued++;
}
static void update_devfreq(struct devfreq *df)
{
    assert(df->live && df->lock && !gpu.mutex);
    updates++;
}
#define devfreq_suspend_device(df) assert(!(df) || (df)->live)
#define devfreq_resume_device(df) assert(!(df) || (df)->live)
static void cancel_work_sync(struct work_struct *w)
{
    assert(!gpu.mutex);
    w->pending = false;
}
"""

QUEUES = r"""
static void producers(void)
{
    mutex_lock(&gpu.mutex);
    kgsl_pwrscale_enable(&gpu);
    kgsl_pwrscale_sleep(&gpu);
    kgsl_pwrscale_wake(&gpu);
    kgsl_pwrscale_update(&gpu);
    kgsl_pwrscale_disable(&gpu, false);
    mutex_unlock(&gpu.mutex);
}
static struct workqueue_struct *create_freezable_workqueue(const char *name)
{
    if (fail == 1) return NULL;
    assert(!live_q++);
    return &queue;
}
static struct kthread_worker *kthread_create_worker(int flags, const char *name)
{
    if (fail == 2) return ERR_PTR(-EIO);
    assert(!live_worker++);
    return &worker;
}
static int msm_adreno_tz_init(void)
{
    if (fail == 3) return -ENODEV;
    assert(!tz++);
    return 0;
}
static void msm_adreno_tz_exit(void) { assert(tz-- == 1 && !main_df.live); }
static struct devfreq *devfreq_add_device(struct device *dev, void *profile, const char *gov, void *data)
{
    assert(!gpu.pwrscale.devfreqptr && !gpu.pwrscale.enabled);
    if (fail == 4) return ERR_PTR(-EAGAIN);
    if (fail == 5) return NULL;
    assert(!main_df.live);
    main_df.live = true;
    return &main_df;
}
static void pwrscale_busmon_create(struct kgsl_device *d, struct platform_device *pdev, unsigned long *t)
{
    assert(!d->pwrscale.enabled && !d->pwrscale.devfreqptr && !bus.live);
    if (!use_bus) return;
    bus.live = true;
    d->pwrscale.bus_devfreq = &bus;
}
static int sysfs_create_link(void *parent, void *target, const char *name)
{
    assert(!gpu.pwrscale.enabled && !gpu.pwrscale.devfreqptr && !link_owned);
    if (fail == 6) return -EEXIST;
    link_owned++;
    return 0;
}
static void sysfs_remove_link(void *parent, const char *name)
{
    assert(link_owned-- == 1 && main_df.live);
}
static void kthread_destroy_worker(struct kthread_worker *k)
{
    struct kthread_work *w = &gpu.pwrscale.devfreq_notify_work;
    assert(k == &worker && !gpu.mutex && live_worker);
    if (w->pending) {
        unsigned long freq = 100;
        int count = queued;
        assert(gpu.pwrscale.closing && !gpu.pwrscale.enabled && main_df.live);
        producers();
        assert(count == queued);
        assert(kgsl_devfreq_target(gpu.dev, &freq, 0) == -ENODEV);
        assert(kgsl_devfreq_get_cur_freq(gpu.dev, &freq) == -ENODEV);
        w->fn(w);
        w->pending = false;
    }
    live_worker--;
}
static void destroy_workqueue(struct workqueue_struct *q)
{
    assert(q == &queue && !gpu.mutex && !live_worker && live_q-- == 1);
    assert(!gpu.pwrscale.devfreq_suspend_ws.pending && !gpu.pwrscale.devfreq_resume_ws.pending);
}
static void devfreq_remove_device(struct devfreq *df)
{
    assert(!gpu.mutex && !live_q && !live_worker && !link_owned && df->live);
    if (df == &main_df) assert(!bus.live);
    df->live = false;
}
"""

INPUT = r"""
struct adreno_device {
    struct work_struct input_work;
    struct { void *notifier_call; } pm_nb;
    struct dispatch *dispatch_ops;
    void *gpu_llc_slice, *gpuhtw_llc_slice;
};
struct adreno_gpudev { void (*remove)(struct adreno_device *); };
struct dispatch { void (*close)(struct adreno_device *); };
static struct adreno_device adreno;
static struct adreno_gpudev ops;
static struct { struct kgsl_device *private; } adreno_input_handler;
static pthread_rwlock_t rcu = PTHREAD_RWLOCK_INITIALIZER;
static pthread_barrier_t saw_live, closed;
static int pm_calls, input_calls, srcu_calls, scheduled;
static bool racing;
#define ADRENO_DEVICE(d) (&adreno)
#define ADRENO_GPU_DEVICE(a) (&ops)
#define trace_array_put(...) ((void)0)
#define kgsl_qcom_va_md_unregister(...) ((void)0)
#define adreno_coresight_remove(...) ((void)0)
#define adreno_profile_close(...) ((void)0)
#define llcc_slice_putd(...) ((void)0)
#define srcu_cleanup_notifier_head(...) (++srcu_calls)
#define component_unbind_all(...) ((void)0)
#define kgsl_bus_close(...) ((void)0)
#define qcom_dcvs_unregister_voter(...) ((void)0)
#define clear_bit(...) ((void)0)
#define input_unregister_handler(h) (++input_calls)
#define unregister_pm_notifier(n) (++pm_calls)
#define rcu_read_lock() assert(!pthread_rwlock_rdlock(&rcu))
#define rcu_read_unlock() assert(!pthread_rwlock_unlock(&rcu))
static void schedule_work(struct work_struct *w)
{
    assert(!scheduled++);
    pthread_barrier_wait(&saw_live);
    pthread_barrier_wait(&closed);
    w->pending = true;
}
static void synchronize_rcu(void)
{
    assert(!READ_ONCE(gpu.pdev_loaded));
    if (racing) pthread_barrier_wait(&closed);
    assert(!pthread_rwlock_wrlock(&rcu));
    assert(!pthread_rwlock_unlock(&rcu));
}
static int releases, periods;
#define complete_all(p) (++releases)
static int timer_shutdown_sync(int *timer)
{
    assert(!adreno.input_work.pending && !adreno.pm_nb.notifier_call);
    assert(!adreno_input_handler.private && scheduled == (int)racing);
    assert(*timer >= 0 && !gpu.mutex);
    int old = *timer;
    *timer = -1;
    return old;
}
static void queue_period(struct work_struct *w)
{
    assert(gpu.work_period_timer == -1 && w == &gpu.work_period_ws);
    w->pending = true;
}
static void flush_work(struct work_struct *w)
{
    assert(gpu.work_period_timer == -1 && w == &gpu.work_period_ws);
    if (w->pending) periods++;
    w->pending = false;
}
#define queue_work(q,w) queue_period(w)
#define kthread_destroy_worker(k) assert(!gpu.work_period_ws.pending && !gpu.pwrscale.enabled)
#define kgsl_device_snapshot_close(d) ((void)0)
#define idr_destroy(p) ((void)0)
#define kgsl_device_events_remove(d) ((void)0)
#define kgsl_free_globals(d) ((void)0)
#define kgsl_pwrctrl_close(d) ((void)0)
#define kgsl_device_debugfs_close(d) ((void)0)
#define _unregister_device(d) assert(!gpu.idle_check_ws.pending && gpu.idle_timer == -1)
"""

TESTS = r"""
static void setup(void)
{
    gpu.ftbl = &ftbl;
    gpu.dev = &platform.dev;
    gpu.pdev = &platform;
    gpu.dev->data = &gpu;
    gpu.pwrctrl.bus_control = true;
    gpu.pwrctrl.ddr_table_count = 2;
    gpu.pwrctrl.num_pwrlevels = 2;
    gpu.pwrctrl.pwrlevels[0].gpu_freq = 100;
    gpu.pwrctrl.pwrlevels[1].gpu_freq = 50;
}
static void balanced(void)
{
    assert(!live_q && !live_worker && !tz && !link_owned && !bus.live && !main_df.live);
    assert(!gpu.mutex && !gpu.pwrscale.enabled && !gpu.pwrscale.devfreqptr);
    assert(!gpu.pwrscale.devfreq_wq && !gpu.pwrscale.devfreq_notify_worker);
    assert(!gpu.pwrscale.bus_devfreq && !gpu.pwrscale.devfreq_link);
}
static void failures(void)
{
    const int errors[] = {0, -ENOMEM, -EIO, -ENODEV, -EAGAIN, -EINVAL};
    for (fail = 1; fail <= 5; fail++) {
        assert(kgsl_pwrscale_init(&gpu, &platform, "test") == errors[fail]);
        balanced();
        kgsl_pwrscale_close(&gpu);
        kgsl_pwrscale_close(&gpu);
        balanced();
    }
}
static void cycles(void)
{
    for (int i = 0; i < 100; i++) {
        int old = queued, before = updates;
        use_bus = i & 1;
        fail = i & 2 ? 6 : 0;
        assert(!kgsl_pwrscale_init(&gpu, &platform, "test"));
        assert(gpu.pwrscale.enabled && !gpu.pwrscale.closing);
        assert(gpu.pwrscale.devfreq_link == !fail);
        gpu.pwrscale.devfreq_enabled = true;
        producers();
        assert(queued == old + 5);
        kgsl_pwrscale_close(&gpu);
        assert(updates == before + 1 + use_bus);
        assert(!gpu.pwrscale.devfreq_enabled);
        kgsl_pwrscale_close(&gpu);
        producers();
        assert(queued == old + 5 && !changes);
        balanced();
    }
}
static void *touch(void *unused) { adreno_touch_wake(&gpu); return NULL; }

static void unbind_race(void)
{
    pthread_t tid;
    assert(!kgsl_pwrscale_init(&gpu, &platform, "test"));
    gpu.state = KGSL_STATE_SLUMBER;
    racing = true;
    gpu.pdev_loaded = true;
    gpu.idle_timer = gpu.work_period_timer = 1;
    gpu.idle_check_ws.pending = true;
    adreno_input_handler.private = &gpu;
    adreno.pm_nb.notifier_call = &gpu;
    assert(!pthread_barrier_init(&saw_live, NULL, 2));
    assert(!pthread_barrier_init(&closed, NULL, 2));
    assert(!pthread_create(&tid, NULL, touch, NULL));
    pthread_barrier_wait(&saw_live);
    adreno_unbind(&platform.dev);
    assert(!pthread_join(tid, NULL));
    adreno_touch_wake(&gpu);
    adreno_unbind(&platform.dev);
    assert(pm_calls == 1 && input_calls == 1 && srcu_calls == 1 && scheduled == 1);
    assert(!adreno.input_work.pending && !gpu.pdev_loaded);
    assert(periods == 1 && releases == 1);
    assert(!pthread_barrier_destroy(&closed));
    assert(!pthread_barrier_destroy(&saw_live));
    balanced();
}

static void failed_probe(void)
{
    fail = 4;
    assert(kgsl_pwrscale_init(&gpu, &platform, "test") == -EAGAIN);
    gpu.idle_timer = -1;  /* GPU-specific probe did not initialize it. */
    gpu.work_period_ws.pending = true;
    gpu.state = KGSL_STATE_SLUMBER;
    adreno_touch_wake(&gpu);
    adreno_unbind(&platform.dev);
    assert(!pm_calls && !input_calls && !srcu_calls && !scheduled);
    assert(periods == 1 && !releases);
    balanced();
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    setup();
    if (!strcmp(argv[1], "failures")) failures();
    else if (!strcmp(argv[1], "cycles")) cycles();
    else if (!strcmp(argv[1], "partial")) failed_probe();
    else if (!strcmp(argv[1], "unbind")) unbind_race();
    else return 2;
    return 0;
}
"""


class KgslTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.binary = Path(temp.name) / 'kgsl'
        source = cls.binary.with_suffix('.c')
        source.write_text(unit())
        flags = ['-std=gnu11', '-O2', '-Wall', '-Werror', '-pthread']
        if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
            flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                      '-fno-pie', '-no-pie']
        subprocess.run(['gcc', *flags, source, '-o', cls.binary], check=True)

    def test_kgsl_setup_failures(self):
        subprocess.run([self.binary, 'failures'], check=True, timeout=10)

    def test_kgsl_drain_before_removal(self):
        subprocess.run([self.binary, 'cycles'], check=True, timeout=10)

    def test_kgsl_unbind_partial_probe(self):
        subprocess.run([self.binary, 'partial'], check=True, timeout=10)

    def test_kgsl_unbind_touch_race(self):
        subprocess.run([self.binary, 'unbind'], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
