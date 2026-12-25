# SPDX-License-Identifier: GPL-2.0-only
"""Host fault-injection tests for FTUN namespace ownership and Tango32 dispatch."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2] / 'xiaomi/optional/annibale'


class PerNetAndCompatTest(unittest.TestCase):
    def run_c(self, body, *flags):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'check'
            compiler = shlex.split(os.environ.get('HOSTCC', 'cc'))
            subprocess.run(compiler + ['-std=c11', '-Wall', '-Wextra', '-Werror',
                                       '-Wno-unused-parameter', *flags,
                                       '-x', 'c', '-', '-o', str(binary)],
                           input=body, text=True, check=True)
            subprocess.run([binary], check=True)

    def test_ftun_pernet(self):
        header = (ROOT / 'ftun/ftun.h').read_text()
        header = header[header.index('enum {\n  LINUX_MIB_FTUNNUM'):header.index('#define TLS_PAGE_ORDER')]
        main = (ROOT / 'ftun/ftun_main.c').read_text()
        self.assertIn('.id = &ftun_net_id,', main)
        self.assertIn('.size = sizeof(struct ftun_net),', main)
        proc = (ROOT / 'ftun/ftun_proc.c').read_text()
        proc = '\n'.join(line for line in proc.splitlines() if not line.startswith('#include'))
        # Compile the actual C macros, allocation, error paths and show/fini code.
        body = r"""
#include <assert.h>
#include <stdlib.h>
#include <stdio.h>
#include <errno.h>
#define __percpu
#define __net_init
#define __net_exit
#define this_cpu_inc(v) (++(v))
#define this_cpu_dec(v) (--(v))
struct net { void *priv; void *proc_net; };
unsigned int ftun_net_id = 31;
static void *net_generic(const struct net *net, unsigned int id)
{
    assert(id == 31);
    return net->priv;
}
static int alloc_fail, live;
static void *alloc_stats(size_t bytes)
{
    if (alloc_fail)
        return NULL;
    live++;
    return calloc(1, bytes);
}
#define alloc_percpu(type) alloc_stats(sizeof(type))
#define free_percpu(ptr) do { assert((ptr) && live); live--; free(ptr); } while (0)
""" + header + r"""
#ifdef CONFIG_PROC_FS
struct snmp_mib { const char *name; int index; };
struct proc_dir_entry { void *parent; };
struct seq_file { void *private; unsigned long first; unsigned int lines; };
#define SNMP_MIB_ITEM(name, field) {name, field}
#define SNMP_MIB_SENTINEL {NULL, 0}
static int create_fail, entries;
static struct proc_dir_entry *proc_create_net_single(const char *name, int mode,
    void *parent, int (*show)(struct seq_file *, void *), void *arg)
{
    if (create_fail)
        return NULL;
    assert(show && mode == 0444 && parent);
    entries++;
    return parent;
}
static void proc_remove(struct proc_dir_entry *entry)
{
    struct ftun_net *fn = entry->parent;
    assert(fn->entry == entry && fn->stats && entries);
    entries--;
}
static void snmp_get_cpu_field_batch(unsigned long *buf, const struct snmp_mib *list,
                                     struct linux_ftun_mib *stats)
{
    for (int i = 0; list[i].name; i++)
        buf[i] = stats->mibs[list[i].index];
}
static void seq_printf(struct seq_file *seq, const char *fmt, const char *name, unsigned long v)
{
    if (!seq->lines++)
        seq->first = v;
}
#endif
""" + proc + r"""
int main(void)
{
    struct ftun_net first = {0}, second = {0}, broken = {0};
    struct net a = {&first, NULL}, b = {&second, NULL}, c = {&broken, NULL};
#ifdef CONFIG_PROC_FS
    struct proc_dir_entry ep1 = {&first}, ep2 = {&second}, ep3 = {&broken};
    a.proc_net = &ep1;
    b.proc_net = &ep2;
    c.proc_net = &ep3;
#endif
    assert(!ftun_proc_init(&a));
    FTUN_INC_STATS(&a, LINUX_MIB_FTUNCURRTXSW);
    alloc_fail = 1;
    assert(ftun_proc_init(&c) == -ENOMEM && !broken.stats && live == 1);
    alloc_fail = 0;
#ifdef CONFIG_PROC_FS
    create_fail = 1;
    assert(ftun_proc_init(&c) == -ENOMEM && !broken.stats && live == 1);
    assert(entries == 1);
    create_fail = 0;
#endif
    assert(!ftun_proc_init(&b) && first.stats != second.stats && live == 2);
    FTUN_INC_STATS(&b, LINUX_MIB_FTUNCURRTXSW);
    FTUN_INC_STATS(&b, LINUX_MIB_FTUNCURRTXSW);
    assert(first.stats->mibs[LINUX_MIB_FTUNCURRTXSW] == 1);
    assert(second.stats->mibs[LINUX_MIB_FTUNCURRTXSW] == 2);
#ifdef CONFIG_PROC_FS
    struct seq_file sa = {.private=&a}, sb = {.private=&b};
    assert(!ftun_statistics_seq_show(&sa, NULL) && sa.first == 1);
    assert(!ftun_statistics_seq_show(&sb, NULL) && sb.first == 2);
#endif
    ftun_proc_fini(&b);
    assert(!second.stats && live == 1);
    FTUN_DEC_STATS(&a, LINUX_MIB_FTUNCURRTXSW);
    assert(!first.stats->mibs[LINUX_MIB_FTUNCURRTXSW]);
    ftun_proc_fini(&a);
    assert(!first.stats && !live);
#ifdef CONFIG_PROC_FS
    assert(!entries);
#endif
    return 0;
}
"""
        for flags in ([], ['-DCONFIG_PROC_FS']):
            with self.subTest(flags=flags):
                self.run_c(body, *flags)

    def test_tango_position_lock(self):
        source = (ROOT / 'tango/tango32.c').read_text()
        helpers = source[source.index('static struct fd my_fdget_pos('):
                         source.index('static long\ntango32_compat_getdents64(')]
        self.run_c(r"""
#include <assert.h>
#include <stddef.h>
#define FMODE_ATOMIC_POS 1
#define FDPUT_POS_UNLOCK 2
struct operations { int iterate_shared; };
struct file { int f_mode, count, f_pos_lock; struct operations *f_op; };
struct fd { struct file *file; int flags; };
static struct operations ops;
static struct file f1 = {.f_op = &ops};
static int count;
static struct fd fdget(unsigned int fd)
{
    if (fd != 1)
        return (struct fd){NULL, 0};
    count++;
    return (struct fd){&f1, 0};
}
static void fdput(struct fd f)
{
    assert(f.file == &f1 && !f1.f_pos_lock && count == 1);
    count--;
}
static int file_count(struct file *f) { return f->count; }
static void mutex_lock(int *held) { assert(!*held); *held = 1; }
static void mutex_unlock(int *held) { assert(*held); *held = 0; }
""" + helpers + r"""
int main(void)
{
    assert(!my_fdget_pos(0).file && !count);
    for (int i = 0; i < 8; ++i) {
        f1.count = 1 + !!(i & 2);
        f1.f_mode = i & 1;
        ops.iterate_shared = !!(i & 4);
        struct fd f = my_fdget_pos(1);
        assert(f1.f_pos_lock == ((i & 1) && (i & 6)));
        assert(!!(f.flags & FDPUT_POS_UNLOCK) == f1.f_pos_lock);
        my_fdput_pos(f);
        assert(!count && !f1.f_pos_lock);
    }
    return 0;
}
""")

    def test_tango_compat_dispatch(self):
        source = (ROOT / 'tango/tango32.c').read_text()
        dispatch = source[source.index('static long tango32_compat_ioctl('):
                          source.index('static long\ntango32_compat_set_robust_list(')]
        self.run_c(r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <string.h>
#define __user
#define ENOIOCTLCMD 515
struct tango32_compat_ioctl { unsigned int fd, cmd, arg; };
struct file;
struct operations { long (*compat_ioctl)(struct file *, unsigned int, unsigned long); };
struct file { struct operations *f_op; };
struct fd { struct file *file; };
static bool compat;
static int decision, result, called, checks, refs;
static struct operations ops;
static struct file target = {&ops};
static int copy_from_user(void *to, const void *from, unsigned long n)
{
    if (!from)
        return 1;
    memcpy(to, from, n);
    return 0;
}
static struct fd fdget(unsigned int n)
{
    if (n != 4)
        return (struct fd){NULL};
    refs++;
    return (struct fd){&target};
}
static void fdput(struct fd f)
{
    assert(!compat && f.file == &target && refs == 1);
    refs--;
}
static void set_32bit(bool on)
{
    assert(compat != on);
    compat = on;
}
static int security_file_ioctl_compat(struct file *f, unsigned int cmd, unsigned long arg)
{
    assert(compat && f == &target && cmd == 17 && arg == 23);
    checks++;
    return decision;
}
static long handler(struct file *f, unsigned int cmd, unsigned long arg)
{
    assert(!decision && checks && compat && refs == 1);
    called++;
    return result;
}
""" + dispatch + r"""
int main(void)
{
    struct tango32_compat_ioctl in = {1,17,23};
    assert(tango32_compat_ioctl(NULL) == -EFAULT);
    assert(tango32_compat_ioctl(&in) == -EBADF);
    assert(!checks && !called && !compat && !refs);
    in.fd = 4;
    assert(tango32_compat_ioctl(&in) == -ENOTTY && checks == 1);
    ops.compat_ioctl = handler;
    decision = -EACCES;
    assert(tango32_compat_ioctl(&in) == -EACCES && checks == 2 && !called);
    decision = 0;
    result = -ENOIOCTLCMD;
    assert(tango32_compat_ioctl(&in) == -ENOTTY && checks == 3 && called == 1);
    result = -EBUSY;
    assert(tango32_compat_ioctl(&in) == -EBUSY && checks == 4 && called == 2);
    result = 42;
    assert(tango32_compat_ioctl(&in) == 42 && checks == 5 && called == 3);
    assert(!refs && !compat);
    return 0;
}
""")


if __name__ == '__main__':
    unittest.main()
