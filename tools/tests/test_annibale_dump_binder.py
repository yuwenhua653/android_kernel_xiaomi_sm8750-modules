# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual Binder pressure driver against a host fault-injection harness."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[2] / 'xiaomi/millet/annibale/dump_binder.c'

STUBS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef unsigned long long u64;
typedef long long atomic64_t;
typedef unsigned int __poll_t;
typedef int poll_table;
struct inode { int unused; };
struct file { void *private_data; };
struct seq_file { void *private; char buf[512]; size_t len; };
struct proc_dir_entry { int live; };
struct proc_ops {
    int (*proc_open)(struct inode *, struct file *);
    int proc_read, proc_lseek;
    ssize_t (*proc_write)(struct file *, const char *, size_t, loff_t *);
    __poll_t (*proc_poll)(struct file *, poll_table *);
    int (*proc_release)(struct inode *, struct file *);
};
struct irq_work { void (*func)(struct irq_work *); bool queued; };
struct cred { unsigned int euid; };
struct task_struct { int alloc_lock; char comm[16]; };
struct binder_transaction;
struct binder_proc {
    struct task_struct *tsk;
    const struct cred *cred;
    struct { int lock; size_t buffer_size, free_async_space; } alloc;
};
typedef void (*hook_t)(void *, struct binder_proc *, struct binder_transaction *,
                       struct task_struct *, bool, bool);
static hook_t hook, retiring;
static struct binder_proc *in_flight;
static bool fail_register, fail_proc, fail_alloc, fail_open, fail_pin, admin, in_probe;
static int pins, allocations, registered, unregistered, syncs, drains, queued, woke;
static struct proc_dir_entry node;
static const struct proc_ops *ops;

#define __user
#define __init
#define __exit
#define module_init(...)
#define module_exit(...)
#define MODULE_LICENSE(...)
#define MODULE_DESCRIPTION(...)
#define EPOLLIN 1
#define EPOLLRDNORM 64
#define TASK_COMM_LEN 16
#define KUIDT_INIT(x) (x)
#define uid_eq(a, b) ((a) == (b))
#define DEFINE_MUTEX(x) int x
#define DEFINE_SPINLOCK(x) int x
#define mutex_lock(p) assert(!in_probe && ++*(p) == 1)
#define mutex_unlock(p) assert(--*(p) == 0)
#define spin_lock(p) assert(!in_probe && ++*(p) == 1)
#define spin_trylock(p) (*(p) ? 0 : ++*(p))
#define spin_unlock(p) assert(--*(p) == 0)
#define ATOMIC64_INIT(v) (v)
#define atomic64_inc(p) (++*(p))
#define atomic64_read(p) (*(p))
#define DECLARE_WAIT_QUEUE_HEAD(x) int x
#define DEFINE_IRQ_WORK(name, fn) struct irq_work name = {.func = fn}
#define wake_up_interruptible_poll(q, mask) do { assert(!in_probe && (mask) == 65); \
    ++*(q); ++woke; } while (0)
#define poll_wait(file, q, wait) assert(pins && *(q) == woke)
#define capable(c) (admin)
#define copy_from_user(a, b, n) ((b) ? (memcpy((a), (b), (n)), 0) : 1)
#define try_module_get(m) (!fail_pin && ++pins)
#define module_put(m) assert(--pins >= 0)
#define kzalloc(n, flags) (fail_alloc ? NULL : (++allocations, calloc(1, n)))
#define kfree(p) do { assert(--allocations >= 0); free(p); } while (0)
#define seq_read 0
#define seq_lseek 0
#define seq_printf(s, ...) ((s)->len += snprintf((s)->buf + (s)->len, \
    sizeof((s)->buf) - (s)->len, __VA_ARGS__))

static int single_open(struct file *f, int (*show)(struct seq_file *, void *), void *priv)
{
    struct seq_file *s;
    if (fail_open) return -ENOMEM;
    s = calloc(1, sizeof(*s));
    assert(s && show && priv);
    s->private = priv;
    f->private_data = s;
    return 0;
}
static int single_release(struct inode *i, struct file *f)
{
    free(f->private_data);
    f->private_data = NULL;
    return 0;
}
static struct proc_dir_entry *proc_create(const char *name, int mode, void *parent,
                                          const struct proc_ops *fops)
{
    assert(!node.live && !parent && !strcmp(name, "mi_bindermeminfo") && mode == 0600);
    if (fail_proc) return NULL;
    node.live = 1;
    ops = fops;
    return &node;
}
static void proc_remove(struct proc_dir_entry *p)
{
    assert(!pins && !allocations && p == &node && p->live);
    p->live = 0;
}
static void irq_work_queue(struct irq_work *work)
{
    assert(in_probe);
    work->queued = true;
    queued++;
}
static void flush_irq(struct irq_work *work)
{
    if (work->queued) {
        work->queued = false;
        work->func(work);
    }
}
static void irq_work_sync(struct irq_work *work)
{
    assert(!hook && !retiring && syncs == drains + 1);
    flush_irq(work);
    drains++;
}
static int register_trace_android_vh_binder_proc_transaction_finish(hook_t cb, void *data)
{
    assert(!data && !hook && !retiring);
    if (fail_register) return -ENOMEM;
    hook = cb;
    registered++;
    return 0;
}
static int unregister_trace_android_vh_binder_proc_transaction_finish(hook_t cb, void *data)
{
    assert(!data && hook == cb && !retiring);
    retiring = hook;
    hook = NULL;
    unregistered++;
    return 0;
}
static void tracepoint_synchronize_unregister(void)
{
    assert(!hook && retiring && unregistered == syncs + 1);
    if (in_flight) {
        in_probe = true;
        retiring(NULL, in_flight, NULL, NULL, false, false);
        in_probe = false;
        in_flight = NULL;
    }
    retiring = NULL;
    syncs++;
}
"""

TESTS = r"""
static struct file a, b;
static struct cred owner = {1000};
static struct task_struct leader = {.comm = "system_server"};
static struct binder_proc dest = {.tsk = &leader, .cred = &owner,
                                  .alloc = {.buffer_size = 1000, .free_async_space = 100}};

static ssize_t command(const char *buf, size_t n)
{
    return ops->proc_write(&a, buf, n, NULL);
}
static void emit(struct binder_proc *p, bool pending, bool sync)
{
    assert(hook);
    in_probe = true;
    hook(NULL, p, NULL, NULL, pending, sync);
    in_probe = false;
}
static __poll_t ready(struct file *f)
{
    return ops->proc_poll(f, NULL);
}
static const char *report(struct file *f)
{
    struct seq_file *s = f->private_data;
    s->len = 0;
    assert(!pressure_show(s, NULL) && !ready(f));
    return s->buf;
}
static void controls(void)
{
    fail_proc = true;
    assert(pressure_init() == -ENOMEM && !node.live && !hook);
    fail_proc = false;
    assert(!pressure_init() && node.live && !hook && !enabled);
    fail_pin = true;
    assert(ops->proc_open(NULL, &a) == -ENODEV && !pins);
    fail_pin = false;
    fail_alloc = true;
    assert(ops->proc_open(NULL, &a) == -ENOMEM && !pins);
    fail_alloc = false;
    fail_open = true;
    assert(ops->proc_open(NULL, &a) == -ENOMEM && !pins && !allocations);
    fail_open = false;
    assert(!ops->proc_open(NULL, &a) && !ops->proc_open(NULL, &b) && pins == 2);
    assert(!ready(&a) && !ready(&b) && strstr(report(&a), "enabled 0\n"));
    assert(command("1", 1) == -EPERM);
    admin = true;
    assert(command("", 0) == -EINVAL && command(NULL, 1) == -EFAULT);
    assert(command("1\0", 2) == -EINVAL && command("1\n ", 3) == -EINVAL);
    assert(command("2", 1) == -EINVAL && command("-1", 2) == -EINVAL);
    assert(command("0", 1) == 1 && !enabled && !hook && !woke);
    fail_register = true;
    assert(command("1", 1) == -ENOMEM && !enabled && !hook && !woke);
    fail_register = false;
    assert(command("1\n", 2) == 2 && enabled && hook);
    assert(command("1", 1) == 1 && registered == 1 && woke == 1);
    assert(ready(&a) == 65 && ready(&b) == 65);
    assert(strstr(report(&a), "enabled 1\n") && ready(&b));
    report(&b);
}
static void filters(void)
{
    emit(NULL, true, false);
    emit(&dest, true, true);
    dest.cred = NULL;
    emit(&dest, true, false);
    dest.cred = &owner;
    owner.euid = 10001;
    emit(&dest, true, false);
    owner.euid = 1000;
    strcpy(leader.comm, "system_serverX");
    emit(&dest, true, false);
    strcpy(leader.comm, "system_server");
    assert(!stats.samples && !skipped && !queued);
    dest.tsk = NULL;
    emit(&dest, false, false);
    dest.tsk = &leader;
    leader.alloc_lock = 1;
    emit(&dest, false, false);
    assert(leader.alloc_lock == 1);
    leader.alloc_lock = 0;
    dest.alloc.lock = 1;
    emit(&dest, false, false);
    assert(dest.alloc.lock == 1 && !leader.alloc_lock);
    dest.alloc.lock = 0;
    stats_lock = 1;
    emit(&dest, false, false);
    assert(stats_lock == 1 && !dest.alloc.lock);
    stats_lock = 0;
    dest.alloc.buffer_size = 0;
    emit(&dest, false, false);
    dest.alloc.buffer_size = 1000;
    dest.alloc.free_async_space = 501;
    emit(&dest, false, false);
    assert(skipped == 6 && !stats.samples && !queued && !ready(&a));
}
static void pressure_edges(void)
{
    dest.alloc.free_async_space = 100;
    emit(&dest, false, false);
    assert(!ready(&a) && stats.samples == 1 && !stats.low);
    dest.alloc.free_async_space = 99;
    emit(&dest, true, false);
    dest.alloc.free_async_space = 0;
    emit(&dest, false, false);
    assert(queued == 1 && woke == 1 && notify.queued && stats.low);
    flush_irq(&notify);
    assert(woke == 2 && ready(&a) && ready(&b));
    assert(!strcmp(report(&a), "enabled 1\nasync_samples 3\npending_samples 1\n"
                  "low_samples 2\nlow_entries 1\nlast_low 1\nskipped 6\n"));
    assert(!ready(&a) && ready(&b));
    dest.alloc.free_async_space = 500;
    emit(&dest, true, false);
    assert(ready(&a) && !stats.low && stats.low_entries == 1 && queued == 2);
    dest.alloc.free_async_space = 1;
    emit(&dest, true, false);
    assert(stats.low_entries == 2 && queued == 3 && stats.pending == 3);
    assert(command("0\n", 2) == 2 && !enabled && !hook && !stats.low && !notify.queued);
    assert(woke == 4 && drains == 1 && syncs == 1 && !retiring);
    assert(command("0", 1) == 1 && unregistered == 1 && !notify.queued);
    assert(strstr(report(&a), "enabled 0\nasync_samples 5\n"));
}
int main(void)
{
    controls();
    filters();
    pressure_edges();
    assert(command("1", 1) == 1 && registered == 2 && enabled && hook);
    assert(!ops->proc_release(NULL, &a) && !ops->proc_release(NULL, &b));
    assert(!allocations && !pins);
    in_flight = &dest;
    pressure_exit();
    assert(!node.live && !enabled && !hook && !retiring && !in_flight);
    assert(!notify.queued && queued == 4 && drains == 2 && syncs == 2);
    assert(registered == unregistered && !stats_lock && !control_lock);
    assert(!leader.alloc_lock && !dest.alloc.lock && stats.samples == 6);
    return 0;
}
"""


class DumpBinderTests(unittest.TestCase):
    def test_filters_edges_readers_failures_and_teardown(self):
        driver = '\n'.join(line for line in SOURCE.read_text().splitlines()
                           if not line.startswith('#include '))
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'binder-pressure-test'
            flags = ['-std=gnu11', '-Wall', '-Werror', '-O1']
            if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fno-pie', '-no-pie', '-fsanitize=address,undefined',
                          '-fno-sanitize-recover=all']
            subprocess.run([os.getenv('CC', 'gcc'), *flags, '-x', 'c', '-', '-o', str(exe)],
                           input=STUBS + driver + TESTS, text=True, check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
