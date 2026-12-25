# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real RSS thresholds and registration rollback off-device."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2] / 'xiaomi/monitor/annibale/rss_monitor'
HOST = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <limits.h>
typedef uint64_t u64;
#define HZ 250UL
#include "rss_policy.h"
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(a[0]))
#define lockdep_assert_held(x) ((void)0)
struct rss_entry { int node; };
struct hlist_node { int n; };
static int active_exit, active_rss, flushes, syncs, stage, failure;
static unsigned long settings[STATS], window, jiffies, used, entries;
static int table[3], events;
static int reg_exit(void) {
    assert(!active_exit && !active_rss);
    if (failure == 1) return -12;
    active_exit = 1;
    return 0;
}
static int reg_rss(void) {
    assert(active_exit && !active_rss);
    if (failure == 2) return -16;
    active_rss = 1;
    return 0;
}
#define tracepoint_probe_register(a,b,c) reg_exit()
#define register_trace_rss_stat(a,b) reg_rss()
#define unregister_trace_rss_stat(a,b) do {assert(active_rss-- == 1); stage = 1;} while (0)
#define tracepoint_probe_unregister(a,b,c) do {assert(!active_rss && active_exit-- == 1); stage = 2;} while (0)
#define tracepoint_synchronize_unregister() do {assert(stage == 2); stage = 3; syncs++;} while (0)
#define flush_workqueue(wq) do {assert(!(wq) && stage == 3); stage = 4; flushes++;} while (0)
#define hlist_for_each_entry_safe(e,t,h,n) for ((e)=0,(t)=0; *(h) && (t); )
#define hlist_del(n) ((void)0)
#define kfree(e) ((void)(e))
"""
MAIN = r"""
int main(void)
{
    unsigned long start = ULONG_MAX - 100;
    unsigned int n = 0;
    assert(valid_setting(ENABLE, 0) && valid_setting(ENABLE, 1));
    assert(!valid_setting(ENABLE, 2) && !valid_setting(STATS, 0));
    assert(!valid_setting(RSS_KB, 0) && !valid_setting(RSS_KB, ULONG_MAX));
    assert(!valid_setting(TIME_MS, 3600001) && !valid_setting(PENDING, 513));
    assert(valid_setting(PENDING, 512) && !valid_setting(RATE, 257));
    assert(!rss_due(100, 101, 2, 0, 0, 12, false));
    assert(rss_due(2000, 1232, 768, 0, 0, 12, false));
    assert(!rss_due(0, UINT64_MAX, 768, 10, 0, 12, true));
    assert(rss_due(UINT64_MAX, 0, 768, 3, ULONG_MAX - 8, 12, true));
    assert(rss_admit(start, &start, &n, 1, 0, 2));
    assert(!rss_admit(148, &start, &n, 1, 0, 2));
    assert(!rss_admit(149, &start, &n, 1, 2, 2) && !n);
    assert(rss_admit(150, &start, &n, 1, 1, 2));
    failure = 1;
    assert(set_enabled(true) == -12 && !active_exit && !syncs);
    failure = 2;
    assert(set_enabled(true) == -16 && !active_exit && !active_rss && syncs == 1);
    failure = 0;
    for (int i=0; i<100; i++) {
        assert(!set_enabled(true) && !set_enabled(true));
        assert(active_exit && active_rss && settings[ENABLE]);
        entries = 4;
        assert(!set_enabled(false) && !set_enabled(false));
        assert(!active_exit && !active_rss && !settings[ENABLE] && !entries);
    }
    assert(flushes == 100 && syncs == 101);
    return 0;
}
"""


class RssMonitorTests(unittest.TestCase):
    def test_policy_and_cleanup(self):
        code = (ROOT / 'rss_monitor.c').read_text()
        body = code[code.index('static int set_enabled('):code.index('static int show_control(')]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'run'
            flags = ['-std=gnu11', '-O2', '-Wall', '-Werror']
            if os.environ.get('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fsanitize=undefined', '-fno-sanitize-recover=all']
            subprocess.run(['gcc', *flags, '-I', ROOT, '-x', 'c', '-', '-o', exe],
                           input=HOST + body + MAIN, text=True, check=True)
            subprocess.run([exe], check=True, timeout=10)

    def test_private_subscription_and_shutdown(self):
        code = (ROOT / 'rss_monitor.c').read_text()
        self.assertIn('.cap_sys_admin = 1', code)
        self.assertIn('!capable(CAP_SYS_ADMIN)', code)
        self.assertIn('entries >= MAX_ENTRIES', code)
        start = code.index('static void __exit monitor_exit')
        order = [code.index(s, start) for s in ('proc_remove(', 'set_enabled(false)',
                                                'genl_unregister_family(', 'destroy_workqueue(')]
        self.assertEqual(order, sorted(order))
