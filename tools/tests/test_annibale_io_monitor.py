# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the production Annibale I/O monitor with host-side fault injection."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2] / 'xiaomi/monitor/annibale/io_monitor'

STUBS = r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef unsigned long long u64;
typedef unsigned int u32, umode_t, blk_status_t, vm_fault_t;
typedef unsigned long pgoff_t;

struct bio { struct { unsigned int bi_size; } bi_iter; };
struct request { unsigned int bytes, op; u64 start_time_ns; };
struct super_block { unsigned int s_magic; };
struct inode { struct super_block *i_sb; void *data; };
struct file { struct inode *inode; };
struct ufs_hba { int dummy; };
struct ufshcd_lrb { int *cmd; u64 issue_time_stamp, compl_time_stamp; };
struct kernel_param { void *arg; };
struct kernel_param_ops {
    int flags;
    int (*set)(const char *, const struct kernel_param *);
    int (*get)(char *, const struct kernel_param *);
};
struct proc_dir_entry { int index; };
struct proc_ops {
    int (*proc_open)(struct inode *, struct file *);
    int proc_read, proc_lseek, proc_release;
    ssize_t (*proc_write)(struct file *, const char *, size_t, loff_t *);
};
struct file_operations {
    int (*open)(struct inode *, struct file *);
    int owner, read, llseek, release;
};
struct miscdevice { int minor; const char *name; const struct file_operations *fops; int mode; };
struct seq_file { void *private; char buf[4096]; size_t len; };

#define __init
#define __exit
#define __user
#define KERNEL_PARAM_OPS_FL_NOARG 1
#define module_param_cb(...)
#define __MODULE_PARM_TYPE(...)
#define MODULE_PARM_DESC(...)
#define MODULE_DESCRIPTION(...)
#define MODULE_LICENSE(...)
#define module_init(x)
#define module_exit(x)
#define THIS_MODULE 1
#define MISC_DYNAMIC_MINOR 255
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define READ_ONCE(v) (v)
#define WRITE_ONCE(v, n) ((v) = (n))
#define DEFINE_SPINLOCK(x) int x
#define DEFINE_MUTEX(x) int x
#define spin_lock_irqsave(p, f) do { (f) = 1; assert(++*(p) == 1); } while (0)
#define spin_unlock_irqrestore(p, f) do { assert(f); assert(--*(p) == 0); } while (0)
#define mutex_lock(p) assert(++*(p) == 1)
#define mutex_unlock(p) assert(--*(p) == 0)
#define hash_long(k, b) ((k) & ((1UL << (b)) - 1))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define NSEC_PER_MSEC 1000000ULL
#define PAGE_SHIFT 12
#define PAGE_SIZE 4096
#define U64_MAX UINT64_MAX
#define F2FS_SUPER_MAGIC 0xf2f52010U
#define VM_FAULT_ERROR 1
#define FG_GC 1
#define BLK_STS_OK 0
#define REQ_OP_READ 0
#define REQ_OP_WRITE 1
#define blk_rq_bytes(r) ((r)->bytes)
#define req_op(r) ((r)->op)
#define scsi_bufflen(c) (*(c))
#define file_inode(f) ((f)->inode)
#define pde_data(inode) ((inode)->data)
#define ktime_get_ns() now
#define ktime_to_ns(t) (t)
#define scnprintf snprintf
#define seq_printf(m, ...) ((m)->len += snprintf((m)->buf + (m)->len, sizeof((m)->buf) - (m)->len, __VA_ARGS__))
#define seq_puts(m, text) seq_printf(m, "%s", text)
#define single_open(f, show, priv) (0)
#define single_release 0
#define seq_read 0
#define seq_lseek 0

static u64 now = 10;
static unsigned long current = 77;
static int proc_count, fail_proc, proc_calls, misc_live, fail_misc;
static int attached, fail_attach, synchronizations;
static struct proc_dir_entry nodes[64];

static int copy_from_user(void *to, const void *from, size_t n)
{
    if (!from) return 1;
    memcpy(to, from, n);
    return 0;
}

static int kstrtouint(const char *s, int base, unsigned int *dst)
{
    char *end;
    unsigned long n = strtoul(s, &end, base);
    if (end == s || (*end && strcmp(end, "\n"))) return -EINVAL;
    if (n > UINT_MAX) return -ERANGE;
    *dst = n;
    return 0;
}

static int kstrtobool(const char *s, bool *value)
{
    if (strcmp(s, "0") && strcmp(s, "1")) return -EINVAL;
    *value = *s == '1';
    return 0;
}

static struct proc_dir_entry *proc_mkdir(const char *name, struct proc_dir_entry *parent)
{
    assert(parent ? parent == nodes : !strcmp(name, "io_monitor"));
    if (++proc_calls == fail_proc) return NULL;
    return &nodes[proc_count++];
}

static struct proc_dir_entry *proc_create_data(const char *name, umode_t mode,
        struct proc_dir_entry *parent, const struct proc_ops *ops, void *data)
{
    assert(parent && ops && data && name && (mode == 0400 || mode == 0600));
    if (++proc_calls == fail_proc) return NULL;
    return &nodes[proc_count++];
}

static void proc_remove(struct proc_dir_entry *root)
{
    assert(root == nodes && proc_count);
    proc_count = 0;
}

static int misc_register(struct miscdevice *m)
{
    assert(!misc_live && m->mode == 0400 && !strcmp(m->name, "io_monitor"));
    if (fail_misc) return -EBUSY;
    misc_live++;
    return 0;
}

static void misc_deregister(struct miscdevice *m)
{
    assert(m && --misc_live == 0);
}

static int register_hook(int index)
{
    assert(index == attached);
    if (index == fail_attach) return -ENOMEM;
    attached++;
    return 0;
}

static void unregister_hook(int index)
{
    assert(--attached == index);
}

static void tracepoint_synchronize_unregister(void)
{
    assert(!attached);
    synchronizations++;
}
"""

TESTS = r"""
static ssize_t put(const char *name, const char *data, size_t n)
{
    for (size_t i = 0; i < ARRAY_SIZE(entries); i++) {
        if (!strcmp(entries[i].name, name)) {
            struct inode ino = { .data = (void *)&entries[i] };
            struct file f = { &ino };
            return io_write(&f, data, n, NULL);
        }
    }
    abort();
}

static void rollback(void)
{
    for (fail_proc = 1; fail_proc <= 5 + (int)ARRAY_SIZE(entries); fail_proc++) {
        proc_calls = 0;
        assert(io_monitor_init() == -ENOMEM && !proc_count && !ready && !misc_live);
    }
    fail_proc = 0;
    fail_misc = 1;
    assert(io_monitor_init() == -EBUSY && !proc_count && !ready && !misc_live);
    fail_misc = 0;
    assert(!io_monitor_init() && ready && misc_live && !attached && !enabled);
    assert(put("enable", "1\0x", 3) == -EINVAL);
    assert(put("enable", NULL, 1) == -EFAULT);
    assert(put("enable", "2", 1) == -EINVAL);
    assert(put("enable", "", 0) == -EINVAL);
    assert(put("enable", "1", 17) == -EINVAL);
    assert(put("block_info", "1", 1) == -EPERM);
    assert(put("reset_stat", "0", 1) == -EINVAL);
    assert(put("block_thresh", "3600001", 7) == -ERANGE);
    assert(put("ufs_enabled", "3", 1) == -EINVAL);
    for (fail_attach = 0; fail_attach < 14; fail_attach++) {
        assert(put("enable", "1", 1) == -ENOMEM);
        assert(!enabled && !attached && synchronizations == fail_attach + 1);
    }
    assert(put("enable", "1\n", 2) == 2 && enabled && attached == 14);
    assert(put("enable", "1", 1) == 1 && attached == 14);
}

static void requests(void)
{
    struct bio b = { { 4096 } };
    struct request rq = { 4096, REQ_OP_READ, 1 };

    io_queue(NULL, &b);
    io_getrq(NULL, &b);
    io_insert(NULL, &rq);
    io_issue(NULL, &rq);
    assert(metrics[IO_BIO_QUEUE].bytes == 4096 && metrics[IO_BIO_GETRQ].events == 1);
    assert(metrics[IO_INSERT].events == 1 && metrics[IO_DISPATCH].events == 1);
    io_complete(NULL, &rq, BLK_STS_OK, 1024);
    assert(!metrics[IO_COMPLETE].timed);
    rq.bytes -= 1024;
    now += 5 * NSEC_PER_MSEC;
    io_complete(NULL, &rq, 1, rq.bytes);
    assert(metrics[IO_COMPLETE].timed == 1 && metrics[IO_COMPLETE].slow == 1);
    assert(metrics[IO_READ_DONE].bytes == 4096 && metrics[IO_READ_DONE].errors == 1);
    rq.op = REQ_OP_WRITE;
    io_issue(NULL, &rq);
    rq.start_time_ns++;
    io_complete(NULL, &rq, 0, rq.bytes);
    assert(metrics[IO_COMPLETE].dropped == 1);
    assert(metrics[IO_WRITE_DONE].bytes == rq.bytes);

    assert(put("block_enabled", "0", 1) == 1);
    io_complete(NULL, &rq, 0, rq.bytes);
    assert(metrics[IO_WRITE_DONE].events == 2 && metrics[IO_COMPLETE].events == 3);
    assert(put("block_enabled", "1", 1) == 1);
    assert(put("reset_stat", "1", 1) == 1);
    for (unsigned int i = 0; i < IO_WAYS + 1; i++)
        io_start(IO_COMPLETE, 1 + 512 * i, 0, i + 1);
    io_finish(IO_COMPLETE, 1, 0, 10);
    io_finish(IO_COMPLETE, 513, 0, 10);
    assert(metrics[IO_COMPLETE].dropped == 2 && metrics[IO_COMPLETE].total_ns == 8);
    io_finish(IO_COMPLETE, 1025, 0, 1);
    assert(metrics[IO_COMPLETE].dropped == 3);
    epoch[IO_BLOCK] = UINT_MAX;
    assert(put("reset_stat", "1", 1) == 1);
    assert(epoch[IO_BLOCK] == 1 && !metrics[IO_COMPLETE].events);
}

static void filesystem(void)
{
    struct super_block sb = { F2FS_SUPER_MAGIC };
    struct inode ino = { .i_sb = &sb };
    struct file file = { &ino };

    assert(put("fsync_thresh", "2", 1) == 1);
    io_sync_begin(NULL, &ino);
    current++;
    io_sync_begin(NULL, &ino);
    now += NSEC_PER_MSEC;
    io_sync_end(NULL, &ino, 0, 0, 0);
    current--;
    now += NSEC_PER_MSEC;
    io_sync_end(NULL, &ino, 0, 0, -EIO);
    assert(metrics[IO_FSYNC].total_ns == 3 * NSEC_PER_MSEC);
    assert(metrics[IO_FSYNC].max_ns == 2 * NSEC_PER_MSEC);
    assert(metrics[IO_FSYNC].errors == 1 && metrics[IO_FSYNC].slow == 1);
    io_sync_begin(NULL, &ino);
    assert(put("f2fs_enabled", "0", 1) == 1);
    assert(put("f2fs_enabled", "1", 1) == 1);
    io_sync_end(NULL, &ino, 0, 0, 0);
    assert(metrics[IO_FSYNC].timed == 2 && metrics[IO_FSYNC].dropped == 1);

    io_gc_begin(NULL, &sb, FG_GC, false, 0, 0, 0, 0, 0, 0, 0, 0);
    io_checkpoint(NULL, &sb, 0, "start block_ops");
    io_checkpoint(NULL, &sb, 0, "finish block_ops");
    assert(!metrics[IO_CHECKPOINT].events);
    now += 3 * NSEC_PER_MSEC;
    io_checkpoint(NULL, &sb, 0, "finish checkpoint");
    io_gc_end(NULL, &sb, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0);
    io_gc_end(NULL, &sb, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0);
    assert(metrics[IO_CHECKPOINT].timed == 1 && metrics[IO_GC_FG].timed == 1);
    assert(metrics[IO_GC_UNKNOWN].dropped == 1 && !metrics[IO_GC_BG].events);

    io_read_request(NULL, &file, 0, 40);
    io_map_range(NULL, &file, 10, 11, VM_FAULT_ERROR);
    io_map_range(NULL, &file, 10, 9, 0);
    io_map_range(NULL, &file, 0, ULONG_MAX, 0);
    sb.s_magic = 0;
    io_read_request(NULL, &file, 0, 1024);
    assert(metrics[IO_READ].bytes == 40);
    assert(metrics[IO_MAP].bytes == 8192 && metrics[IO_MAP].errors == 1);
}

static void ufs_and_reporting(void)
{
    struct ufshcd_lrb lrb = { .issue_time_stamp = now };
    int bytes = 128;
    struct seq_file seq = { 0 };
    struct kernel_param param = { &switches[IO_PROC] };
    char buf[PAGE_SIZE];

    io_ufs_send(NULL, NULL, &lrb);
    io_ufs_done(NULL, NULL, &lrb);
    assert(!metrics[IO_UFS_SEND].events && !metrics[IO_UFS_DONE].events);
    lrb.cmd = &bytes;
    io_ufs_send(NULL, NULL, &lrb);
    now += 11 * NSEC_PER_MSEC;
    lrb.compl_time_stamp = now;
    io_ufs_done(NULL, NULL, &lrb);
    assert(metrics[IO_UFS_SEND].events == 1 && metrics[IO_UFS_DONE].slow == 1);
    assert(!io_show(&seq, NULL));
    assert(strstr(seq.buf, "ufs_complete 1 128 0 1 1 11000000 11000000 0\n"));
    assert(io_param_ops.set("x", &param) == -EINVAL);
    assert(!io_param_ops.set("0", &param) && io_show(&seq, NULL) == -EACCES);
    assert(!io_param_ops.set(NULL, &param));
    assert(io_param_ops.get(buf, &param) == 2 && !strcmp(buf, "Y\n"));
    assert(put("reset_stat", "1", 1) == 1);
    io_ufs_done(NULL, NULL, &lrb);
    assert(!metrics[IO_UFS_DONE].events);
}

int main(void)
{
    rollback();
    requests();
    filesystem();
    ufs_and_reporting();
    assert(put("enable", "0", 1) == 1 && !attached && !enabled);
    assert(put("enable", "1", 1) == 1 && attached == 14);
    io_monitor_exit();
    assert(!ready && !attached && !enabled && !misc_live && !proc_count);
    assert(!control_lock && !stats_lock && synchronizations == 16);
    assert(put("enable", "1", 1) == -ENODEV);
    return 0;
}
"""


class IoMonitorTests(unittest.TestCase):
    def test_aggregate_counters_timers_filters_and_rollback(self):
        code = (ROOT / 'io_monitor.c').read_text()
        driver = '\n'.join(line for line in code.splitlines() if not line.startswith('#include '))
        names = re.findall(r'^IO_WRAPPERS\((\w+), \w+\)$', driver, re.MULTILINE)
        self.assertEqual(len(set(names)), 14)
        self.assertEqual(len(names), 14)
        hooks = ''.join(
            f'#define register_trace_{name}(cb, arg) ((void)(cb), register_hook({i}))\n'
            f'#define unregister_trace_{name}(cb, arg) unregister_hook({i})\n'
            for i, name in enumerate(names))
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'io-monitor-test'
            flags = ['-std=gnu11', '-Wall', '-Werror', '-O1']
            if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fno-pie', '-no-pie', '-fsanitize=address,undefined',
                          '-fno-sanitize-recover=all']
            subprocess.run([os.getenv('CC', 'gcc'), *flags, '-x', 'c', '-', '-o', str(exe)],
                           input=STUBS + hooks + driver + TESTS, text=True, check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
