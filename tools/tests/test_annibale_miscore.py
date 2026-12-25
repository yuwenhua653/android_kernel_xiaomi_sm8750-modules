# SPDX-License-Identifier: GPL-2.0-only
"""Host checks for the OS4-only miscore control decoder and score counters."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2] / 'xiaomi/miscore/annibale'


def section(source, first, last):
    begin = source.index(first)
    return source[begin:source.index(last, begin)]


def unit():
    h = (ROOT / 'miscore.h').read_text()
    c = (ROOT / 'miscore_core.c').read_text()
    return '\n'.join((
        HEADER,
        section(h, '#define MISCORE_MAX_LINK', 'int miscore_nl_init('),
        'static struct miscore_apps apps;',
        section(c, 'static bool is_foreground(', 'static struct network_para_st *lookup_link'),
        section(c, 'static void update_rtt(', 'static void account('),
        section(c, 'static void reset_counters(', 'static void report('),
        section(c, 'static int set_apps(', 'static int edit_link('),
        CONTROLS,
        section(c, 'int miscore_update(', 'void miscore_client_closed('),
        CHECKS,
    ))


HEADER = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <errno.h>
#include <limits.h>
#include <string.h>
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
#define U32_MAX UINT32_MAX
#define before(a,b) ((int32_t)((a)-(b)) < 0)
#define div_u64(a,b) ((a)/(b))
#define WRITE_ONCE(a,b) ((a)=(b))
#define spin_lock_bh(x) ((void)0)
#define spin_unlock_bh(x) ((void)0)
#define mutex_lock(x) ((void)0)
#define mutex_unlock(x) ((void)0)
"""


CONTROLS = r"""
static bool stopping;
static u32 period = 1000, client, edits, arms;
static int set_enabled(bool value) { return 0; }
static int edit_link(u32 index, bool add) { edits++; return 0; }
static void arm_report(void) { arms++; }
"""


CHECKS = r"""
static void check_control(void)
{
    u32 empty = 0, period_ms = 9, data[] = {2, 111, 222};
    struct miscore_link_cmd link = {7, 1};
    assert(miscore_update(2, data, 12, 0) == -EINVAL);
    assert(miscore_update(2, data, 12, 42) == 0 && client == 42 && arms == 1);
    assert(is_foreground(111) && is_foreground(222) && !is_foreground(110));
    for (size_t i = 0; i < 12; i++)
        assert(miscore_update(2, data, i, 43) == -EINVAL);
    data[0] = UINT_MAX;
    assert(miscore_update(2, data, 12, 43) == -EINVAL && is_foreground(222));
    assert(miscore_update(3, &link, 4, 43) == -EINVAL && !edits);
    assert(miscore_update(3, &link, 8, 42) == 0 && edits == 1);
    assert(miscore_update(4, &period_ms, 4, 43) == -EINVAL && period == 1000);
    assert(client == 42 && arms == 1);
    period_ms = 500;
    assert(miscore_update(4, &period_ms, 4, 42) == 0 && period == 500 && arms == 2);
    assert(miscore_update(2, &empty, 4, 42) == 0 && !is_foreground(111));
    stopping = true;
    assert(miscore_update(1, &empty, 4, 43) == -ESHUTDOWN && client == 42);
}

static void check_counters(void)
{
    struct network_para_st p = { .if_index = 8, .rtt = 200000, .rtt_count = 40000 };
    assert(sizeof(p) == 96 && sizeof(struct miscore_report) == 388);
    update_rtt(&p, 200000);
    assert(p.rtt_count == 40001 && p.rtt == 200000);
    update_downlink(&p, 100, UINT_MAX - 1, 1, true, 40);
    assert(p.downlink_tcp_retrans_packets == 1 && p.downlink_tcp_retrans_bytes == 100);
    update_downlink(&p, 20, 10, 10, true, 5);
    update_downlink(&p, 30, 10, 10, true, 6);
    update_downlink(&p, 40, 10, 10, true, 26);
    update_downlink(&p, 50, 10, 10, true, 51);
    assert(p.downlink_tcp_normal_bytes == 20 && p.downlink_tcp_lost_bytes == 120);
    assert(p.downlink_tcp_lost_packets == 3 && p.downlink_tcp_ooo_normal_packets == 1);
    assert(p.downlink_tcp_ooo_bad_packets == 1 && p.downlink_tcp_ooo_very_bad_packets == 1);
    reset_counters(&p);
    assert(p.if_index == 8 && p.rtt == 200000 && !p.rtt_count && !p.downlink_tcp_lost_bytes);
}

int main(int argc, char **argv)
{
    if (argc != 2) return 2;
    if (!strcmp(argv[1], "control")) check_control();
    else if (!strcmp(argv[1], "counters")) check_counters();
    else return 2;
    return 0;
}
"""


class MiscoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.binary = Path(temp.name) / 'score'
        source = cls.binary.with_suffix('.c')
        source.write_text(unit())
        flags = ['-std=gnu11', '-O2', '-Wall', '-Werror']
        if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
            flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                      '-fno-pie', '-no-pie']
        subprocess.run(['gcc', *flags, source, '-o', cls.binary], check=True)

    def test_miscore_control(self):
        subprocess.run([self.binary, 'control'], cwd=self.binary.parent, check=True)

    def test_miscore_counters(self):
        subprocess.run([self.binary, 'counters'], cwd=self.binary.parent, check=True)


if __name__ == '__main__':
    unittest.main()
