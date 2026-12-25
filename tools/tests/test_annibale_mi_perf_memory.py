# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual Annibale AOSP candidate with simulated kernel APIs."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2] / 'xiaomi/mi_perf_memory/annibale'

STUBS = r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>

typedef unsigned long long u64;
typedef long long atomic64_t;
typedef int atomic_t;
typedef unsigned int gfp_t;
typedef unsigned int __poll_t;
typedef int poll_table;
struct seq_file { int value; };
struct inode { int dummy; };
struct file { int dummy; };
struct task_struct { int dummy; } task, other;
struct mem_cgroup { int dummy; } root;
struct proc_dir_entry { int dummy; } proc;
struct kobject { int id; } kobjects[2];
struct attribute { unsigned int mode; };
struct kobj_attribute { struct attribute attr; };
struct attribute_group { struct attribute **attrs; };
struct proc_ops {
    int (*proc_open)(struct inode *, struct file *);
    int proc_read, proc_lseek;
    int (*proc_release)(struct inode *, struct file *);
    __poll_t (*proc_poll)(struct file *, poll_table *);
};
enum scan_balance { SCAN_SENTINEL };
enum { NR_INACTIVE_FILE, NR_ACTIVE_FILE, NR_INACTIVE_ANON, NR_ACTIVE_ANON, NR_FREE_PAGES };

static unsigned int pages[5], budget_ns, batches, partial, cancel_at;
static int step, fail, held, syncs, wakeups, pinned, fail_open, polled;
static bool admin, signalled;
static u64 clock_ns;
static struct task_struct *current = &task;
static struct mem_cgroup *root_mem_cgroup = &root;

#define DEFINE_MUTEX(x) int x
#define DECLARE_WAIT_QUEUE_HEAD(x) int x
#define __init
#define __exit
#define BUILD_BUG_ON(x) _Static_assert(!(x), "build check")
#define PAGE_SHIFT 12
#define THIS_MODULE 1
#define CAP_SYS_ADMIN 21
#define NSEC_PER_MSEC 1000000ULL
#define GFP_KERNEL 1
#define MEMCG_RECLAIM_PROACTIVE 4
#define EPOLLIN 1
#define EPOLLRDNORM 64
#define seq_read 0
#define seq_lseek 0
#define module_init(x)
#define module_exit(x)
#define MODULE_DESCRIPTION(x)
#define MODULE_LICENSE(x)
#define ATOMIC_INIT(x) (x)
#define ATOMIC64_INIT(x) (x)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, y) ((x) = (y))
#define atomic64_inc(p) (++*(p))
#define atomic_read(p) (*(p))
#define atomic64_read(p) (*(p))
#define atomic64_cmpxchg(p, a, b) __sync_val_compare_and_swap(p, a, b)
#define atomic_xchg(p, a) __atomic_exchange_n(p, a, __ATOMIC_SEQ_CST)
#define mutex_lock(p) assert(++*(p) == 1)
#define mutex_unlock(p) assert(--*(p) == 0)
#define mutex_trylock(p) (*(p) ? 0 : ++*(p))
#define capable(x) (admin && (x)==CAP_SYS_ADMIN)
#define signal_pending(p) signalled
#define totalram_pages() 1048576UL
#define global_zone_page_state(id) pages[id]
#define global_node_page_state(id) pages[id]
#define ktime_get_ns() clock_ns
#define try_module_get(m) (++pinned)
#define module_put(m) assert(--pinned == 0)
#define single_open(file, show, data) (fail_open ? -ENOMEM : 0)
#define single_release(inode, file) 0
#define seq_printf(s, fmt, v) ((s)->value = (v))
#define sysfs_emit(buf, fmt, ...) snprintf(buf, 4096, fmt, __VA_ARGS__)
#define wake_up_interruptible_poll(p, mask) do { assert((mask) & EPOLLIN); wakeups++; } while (0)
#define poll_wait(f, q, w) do { assert((q) == &pressure_wait); polled++; } while (0)
#define kernel_kobj NULL
#define __ATTR(name, mode, show, store) { .attr = { mode } }
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))

static bool acquire(int n)
{
    assert(++step == n);
    if (fail == n)
        return false;
    assert(!(held & (1 << n)));
    held |= 1 << n;
    return true;
}
static void release(int n)
{
    assert(held & (1 << n));
    held &= ~(1 << n);
}
static struct kobject *kobject_create_and_add(const char *name, void *unused)
{
    int n = !strcmp(name, "low_free") ? 1 : 3;
    struct kobject *kobj = &kobjects[n == 3];
    kobj->id = n;
    return acquire(n) ? kobj : NULL;
}
static int sysfs_create_group(struct kobject *k, const struct attribute_group *group)
{
    int i;
    for (i=0; group->attrs[i]; i++)
        assert(group->attrs[i]->mode == 0600);
    assert(i == (k->id == 1 ? 2 : 4));
    return acquire(k->id + 1) ? 0 : -EIO;
}
#define sysfs_remove_group(k, g) release((k)->id + 1)
#define kobject_put(k) do { assert(!(held & (1 << ((k)->id + 1)))); release((k)->id); } while (0)
#define register_trace_android_vh_tune_scan_type(fn, p) (acquire(5) ? 0 : -EIO)
#define register_trace_android_vh_shrink_slab_bypass(fn, p) (acquire(6) ? 0 : -EIO)
#define register_trace_android_vh_throttle_direct_reclaim_bypass(fn, p) (acquire(7) ? 0 : -EIO)
#define unregister_trace_android_vh_tune_scan_type(fn, p) release(5)
#define unregister_trace_android_vh_shrink_slab_bypass(fn, p) release(6)
#define unregister_trace_android_vh_throttle_direct_reclaim_bypass(fn, p) release(7)
#define tracepoint_synchronize_unregister() do { assert(!(held & 0xe0)); syncs++; } while (0)
static struct proc_dir_entry *proc_create(const char *name, int mode, void *parent,
                                          const struct proc_ops *ops)
{
    assert(!strcmp(name, "lowmemorykiller") && mode == 0400 && ops->proc_poll);
    return acquire(8) ? &proc : NULL;
}
#define proc_remove(p) do { assert((p)==&proc && !pinned); release(8); } while (0)
static unsigned long try_to_free_mem_cgroup_pages(struct mem_cgroup *, unsigned int,
                                                  unsigned int, unsigned int);
"""

CHECKS = r"""
static unsigned long try_to_free_mem_cgroup_pages(struct mem_cgroup *cg, unsigned int n,
                                                  unsigned int mask, unsigned int flags)
{
    enum scan_balance type = SCAN_SENTINEL;
    bool bypass = false;
    assert(cg == &root && n >= 32 && n <= 1024 && mask == GFP_KERNEL);
    assert(flags == MEMCG_RECLAIM_PROACTIVE && requester == current);
    count_scan(NULL, &type);
    count_slab(NULL, mask, 0, cg, 0, &bypass);
    assert(!bypass && type == SCAN_SENTINEL);
    assert(++batches <= 8);
    if (batches == cancel_at)
        interrupted = 1;
    clock_ns += budget_ns;
    return partial ? partial - 1 : n;
}

#define store(a, s) control_store(NULL, &(a).attr, s, sizeof(s)-1)
static void reset_request(void)
{
    assert(!control_lock && !requester);
    clock_ns += 200 * NSEC_PER_MSEC;
    batches = budget_ns = partial = cancel_at = 0;
    signalled = false;
    interrupted = 0;
}
int main(void)
{
    struct seq_file seq;
    char buf[4096];
    bool skip = false;
    unsigned int n, target;
    int i;

    for (i = 1; i <= 8; i++) {
        step = syncs = 0;
        fail = i;
        assert(mpm_init() < 0 && !held && !online);
        assert(syncs == (i >= 6));
    }
    step = fail = syncs = 0;
    assert(mpm_init() == 0 && online && held == 510);
    assert(!low_enabled && !reclaim_enabled);
    assert(store(greclaim_enable, "2") == -EPERM);
    admin = true;
    assert(store(event, "32") == -EACCES);
    assert(store(greclaim_enable, "7") == -EOPNOTSUPP);
    assert(store(low_free_enable, "2") == -EINVAL);
    assert(store(low_free_parm, "0 100 100") == -ERANGE);
    assert(store(low_free_parm, "200 100 99") == -ERANGE);
    assert(store(low_free_parm, "200 100 100 1") == -EINVAL);
    assert(store(low_free_parm, "200  100\t100\n") > 0);
    assert(store(greclaim_parm, "4096 4096 1024 2048") == -ERANGE);
    assert(store(greclaim_parm, "2048 4096 1024 1048577") == -ERANGE);
    assert(limits.file_low == 0x60000);
    assert(store(greclaim_parm, "2048 4096 1024 2048") > 0);
    assert(store(event, "-1") == -EINVAL);
    assert(store(event, "1\0002") == -EINVAL);
    assert(store(event, "4294967296") == -ERANGE);
    assert(store(event, "1b") == -EINVAL);
    assert(store(event, "33") == -ERANGE);
    assert(store(event, "30") == -EOPNOTSUPP);
    assert(store(event, "") == -EINVAL);
    assert(mpm_parse("1", 129, &n, 1) == -EINVAL);
    for (n = 0; n < 65536; n++) {
        int ret = mpm_target(n, &target);
        if (!ret)
            assert(n >= 10 && n <= 32 && !(n & 2) && target == 256*n);
        else
            assert(n < 10 || n > 32 || (n & 2));
    }

    fail_open = 1;
    assert(pressure_open(NULL, NULL) == -ENOMEM && !pinned);
    fail_open = 0;
    assert(!pressure_open(NULL, NULL) && pinned == 1);
    pressure_sample(NULL, &skip);
    assert(!pending && !skip);
    assert(store(low_free_enable, "1") == 1);
    pages[NR_FREE_PAGES] = 200*256;
    pressure_sample(NULL, &skip);
    assert(!pending);
    pages[NR_FREE_PAGES]--;
    pressure_sample(NULL, &skip);
    pressure_sample(NULL, &skip);
    assert(!skip && pending && wakeups == 1 && notices == 1);
    assert(pressure_poll(NULL, NULL) & EPOLLIN);
    pressure_show(&seq, NULL);
    assert(seq.value == 1 && !pending && !pressure_poll(NULL, NULL) && polled == 2);
    assert(pressure_release(NULL, NULL) == 0 && !pinned);

    assert(store(greclaim_enable, "2") == 1);
    control_lock = 1;
    assert(store(event, "32") == -EBUSY);
    control_lock = 0;
    root_mem_cgroup = NULL;
    assert(store(event, "32") == -ENODEV);
    root_mem_cgroup = &root;
    pages[NR_INACTIVE_FILE] = 4096;
    assert(store(event, "32") == -EAGAIN && !batches);
    reset_request();
    pages[NR_INACTIVE_FILE] = 32768;
    pages[NR_ACTIVE_ANON] = 2049;
    assert(store(event, "32") == -EAGAIN && !batches);
    reset_request();
    assert(store(event, "29") == 2 && batches == 8 && reclaimed == 29*256);
    assert(store(event, "29") == -EAGAIN && batches == 8);
    reset_request();
    pages[NR_ACTIVE_ANON] = 2048;
    assert(store(event, "32") == 2 && batches == 8 && scan_samples == 16 && slab_samples == 16);
    reset_request();
    assert(store(madvise_interrupt, "1") == 1);
    assert(store(event, "32") == -EINTR && !batches);
    reset_request();
    signalled = true;
    assert(store(event, "32") == -EINTR && !batches);
    reset_request();
    cancel_at = 2;
    assert(store(event, "32") == 2 && batches == 2);
    reset_request();
    budget_ns = 50000000;
    assert(store(event, "32") == 2 && batches == 2);
    reset_request();
    partial = 1;
    assert(store(event, "32") == -EAGAIN && batches == 1);
    reset_request();
    partial = 9;
    assert(store(event, "32") == 2 && batches == 1);
    assert(control_show(NULL, &greclaim_parm.attr, buf) > 0 && strstr(buf, "file_up_threshold 4096\n"));
    assert(control_show(NULL, &low_free_parm.attr, buf) > 0 && strstr(buf, "wakeup_kill_count 0\n"));
    assert(!control_lock && !requester);
    mpm_exit();
    assert(!online && !held && syncs == 1);
    assert(pressure_open(NULL, NULL) == -ENODEV && !pinned);
    assert(store(event, "32") == -ENODEV);
    return 0;
}
"""


class MiPerfMemoryTests(unittest.TestCase):
    def test_reclaim_poll_and_rollback(self):
        code = (ROOT / 'mi_perf_memory.c').read_text()
        body = '\n'.join(line for line in code.splitlines() if not line.startswith('#include <'))
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'mpm'
            flags = ['-std=c11', '-Wall', '-Werror', '-O1', '-I', str(ROOT)]
            if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fno-pie', '-no-pie', '-fsanitize=address,undefined',
                          '-fno-sanitize-recover=all']
            subprocess.run(['gcc', *flags, '-x', 'c', '-', '-o', str(exe)],
                           input=STUBS + body + CHECKS, text=True, check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
