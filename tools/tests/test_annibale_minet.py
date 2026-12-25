# SPDX-License-Identifier: GPL-2.0-only
"""Host tests of the actual network parsers and BBR calculation.

Linux UAPI headers and GCC are sufficient. Set ANNIBALE_HOST_SANITIZE=1 to
add AddressSanitizer and UBSan. These tests do not exercise kernel locking,
socket lifetimes, packet delivery, SELinux or module loading.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2] / 'xiaomi/network/annibale'


def section(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def function(source, start):
    return section(source, start, '\n}') + '\n}\n'


def translation_unit():
    policy = (ROOT / 'mibbr/mibbr_config.c').read_text()
    bbr = (ROOT / 'mibbr/tcp_mibbr.c').read_text()
    minet = (ROOT / 'minet/minet_core.c').read_text()
    icmp = (ROOT / 'miicmpfilter/miicmpfilter_core.c').read_text()
    return '\n'.join((
        PREAMBLE,
        section(policy, '#define BBR_UID_MAX', 'static struct proc_dir_entry'),
        function(policy, 'bool is_mibbr_white_app('),
        function(policy, 'static ssize_t bbr_file_write('),
        section(minet, 'typedef struct _flow_id', '/* Keep the Xiaomi wire format'),
        section(minet, '#define MAX_APPS', 'struct minet_app {'),
        function(minet, 'int minet_set_app('),
        function(minet, 'static bool flow_key('),
        function(bbr, 'static u32 bbr_bdp('),
        function(icmp, 'static unsigned int hook_func('),
        CHECKS,
    ))


PREAMBLE = r"""
#include <arpa/inet.h>
#include <assert.h>
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <linux/ip.h>
#include <linux/ipv6.h>
#include <linux/icmp.h>
#include <linux/udp.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
#define __user
#define DEFINE_SPINLOCK(x) int x
#define spin_lock_bh(p) (void)(p)
#define spin_unlock_bh(p) (void)(p)
#define mutex_lock(p) ((void)0)
#define mutex_unlock(p) ((void)0)
#define READ_ONCE(p) (p)
#define WRITE_ONCE(p,v) ((p)=(v))
#define min_t(t,a,b) ((t)(a)<(t)(b)?(t)(a):(t)(b))
#define unlikely(a) (a)
#define struct_size(p,m,n) (sizeof(*(p)) + sizeof(*(p)->m)*(n))
#define CAP_NET_ADMIN 12

struct file;
static bool admin;
static bool capable(int cap) { return admin && cap == CAP_NET_ADMIN; }
static int copy_from_user(void *dst, const void *src, size_t n)
{
    if (!src)
        return n;
    memcpy(dst, src, n);
    return 0;
}
static char *strim(char *s)
{
    size_t n = strlen(s);
    while (n && isspace((unsigned char)s[n-1]))
        s[--n] = 0;
    while (isspace((unsigned char)*s))
        ++s;
    return s;
}
static int kstrtou32(const char *s, int radix, u32 *dst)
{
    char *end;
    errno = 0;
    unsigned long v = strtoul(s, &end, radix);
    if (!*s || *end || errno || v > UINT_MAX || *s == '-')
        return -EINVAL;
    *dst = v;
    return 0;
}

struct minet_app;
struct _set_app;
static int updates;
static int add_apps(const struct _set_app *sa) { updates++; return 0; }
static void remove_app(struct minet_app *app) { updates++; }
static struct minet_app *find_app(u32 uid) { return NULL; }
static void clear_app(void) { updates++; }

struct bbr { u32 min_rtt_us; };
struct sock { u32 srtt_us; struct bbr bbr; };
#define tcp_sk(x) (x)
#define inet_csk_ca(sk) (&(sk)->bbr)
#define BBR_SCALE 8
#define BW_UNIT 16777216
#define TCP_INIT_CWND 10
static int bbr_enable_opt = 1, bbr_rtt_factor, bbr_srtt_factor = 5, bbr_mrtt_factor = 10;

#define NF_ACCEPT 1
#define IP_MAX_LEN 16
#define IP_OFFSET 0x1fff
struct sk_buff { unsigned char *data; int len; };
struct dev { char name[16]; };
struct nf_hook_state { struct dev *out; };
#define skb_network_offset(x) 0
static void *skb_header_pointer(struct sk_buff *skb, int off, int size, void *dst)
{
    if (off < 0 || size < 0 || off > skb->len - size)
        return NULL;
    memcpy(dst, skb->data + off, size);
    return dst;
}
static int events, last_port;
static void send_nl_msg(unsigned short p, const char *ip, const char *iface)
{
    events++;
    last_port = p;
}
"""


CHECKS = r"""
static void check_policy(void)
{
    char uids[] = "10001,10003,10021\n";
    char tmp[256] = {0};
    assert(bbr_file_write(NULL, uids, strlen(uids), NULL) == -EPERM);
    assert(!is_mibbr_white_app(10001));
    admin = true;
    assert(bbr_file_write(NULL, uids, strlen(uids), NULL) == (ssize_t)strlen(uids));
    assert(is_mibbr_white_app(10001) && is_mibbr_white_app(10021));
    assert(!is_mibbr_white_app(10002));
    for (int i = 0; i < 31; i++)
        strcat(tmp, i ? ",1" : "1");
    assert(bbr_file_write(NULL, tmp, strlen(tmp), NULL) == -E2BIG);
    assert(bbr_file_write(NULL, "1,,3", 4, NULL) == -EINVAL);
    assert(bbr_file_write(NULL, "-3", 2, NULL) == -EINVAL);
    assert(bbr_file_write(NULL, "1", 2, NULL) == -EINVAL);
    assert(bbr_file_write(NULL, tmp, sizeof(tmp), NULL) == -EINVAL);
    assert(bbr_file_write(NULL, NULL, 1, NULL) == -EFAULT);
    assert(is_mibbr_white_app(10001) && !is_mibbr_white_app(1));
    assert(bbr_file_write(NULL, "clear\n", 6, NULL) == 6);
    assert(!is_mibbr_white_app(10001));
}

static void check_command(void)
{
    _Alignas(4) unsigned char data[16] = {0};
    set_app *sa = (set_app *)data;
    assert(sizeof(flow_id) == 40 && sizeof(app_flow_info) == 56);
    assert(offsetof(notify_flow, afi) == 12);
    sa->type = 1;
    sa->opt = 1;
    sa->cnt = 2;
    for (int i = 0; i < 16; i++)
        assert(minet_set_app(sa, i) == -EINVAL);
    assert(!updates);
    assert(minet_set_app(sa, 16) == 0 && updates == 1);
    sa->cnt = UINT_MAX;
    assert(minet_set_app(sa, 16) == -EINVAL && updates == 1);
    sa->cnt = 0;
    sa->opt = 3;
    assert(minet_set_app(sa, 8) == 0 && updates == 2);
}

static void check_flow(void)
{
    _Alignas(8) unsigned char packet[48] = {0};
    struct sk_buff skb = { .data = packet, .len = 28 };
    struct iphdr *v4 = (struct iphdr *)packet;
    struct ipv6hdr *v6 = (struct ipv6hdr *)packet;
    struct udphdr *udp = (struct udphdr *)(packet + 24);
    flow_id id = {0};
    v4->version = 4;
    v4->ihl = 6;
    v4->protocol = IPPROTO_UDP;
    udp->source = htons(1010);
    udp->dest = htons(2020);
    assert(flow_key(&skb, PF_INET, false, &id) && id.dest_port == 2020);
    assert(flow_key(&skb, PF_INET, true, &id) && id.dest_port == 1010);
    skb.len--;
    assert(!flow_key(&skb, PF_INET, true, &id));
    memset(packet, 0, sizeof(packet));
    v6->version = 6;
    v6->nexthdr = IPPROTO_TCP;
    udp = (struct udphdr *)(packet + 40);
    udp->source = htons(1234);
    udp->dest = htons(4321);
    skb.len = 44;
    assert(flow_key(&skb, PF_INET6, true, &id) && id.dest_port == 1234);
    assert(flow_key(&skb, PF_INET6, false, &id) && id.dest_port == 4321);
    skb.len--;
    assert(!flow_key(&skb, PF_INET6, false, &id));
}

static void check_bbr(void)
{
    struct sock sk = { .srtt_us = 8 * 160, .bbr = { .min_rtt_us = 120 } };
    assert(bbr_bdp(&sk, BW_UNIT, 256) == 80);
    bbr_rtt_factor = 10;
    assert(bbr_bdp(&sk, BW_UNIT, 256) == 160);
    bbr_enable_opt = 0;
    assert(bbr_bdp(&sk, BW_UNIT, 256) == 120);
    sk.bbr.min_rtt_us = UINT_MAX;
    assert(bbr_bdp(&sk, BW_UNIT, 256) == TCP_INIT_CWND);
}

static void check_icmp(void)
{
    struct dev dev = { .name = "wlan1" };
    struct nf_hook_state st = { .out = &dev };
    _Alignas(8) unsigned char pkt[64] = {0};
    struct sk_buff skb = { .data = pkt };
    struct iphdr *ip = (struct iphdr *)pkt;
    struct iphdr *inner = (struct iphdr *)(pkt + 32);
    ip->version = 4;
    ip->ihl = 6;
    ip->protocol = IPPROTO_ICMP;
    ((struct icmphdr *)(pkt + 24))->type = ICMP_DEST_UNREACH;
    inner->version = 4;
    inner->ihl = 6;
    inner->protocol = IPPROTO_UDP;
    ((struct udphdr *)(pkt + 56))->dest = htons(12345);
    for (int i = 0; i < 64; i++) {
        skb.len = i;
        assert(hook_func(NULL, &skb, &st) == NF_ACCEPT && !events);
    }
    skb.len = 64;
    assert(hook_func(NULL, &skb, &st) == NF_ACCEPT && events == 1 && last_port == 12345);
    inner->frag_off = htons(5);
    assert(hook_func(NULL, &skb, &st) == NF_ACCEPT && events == 1);
    inner->frag_off = 0;
    inner->protocol = IPPROTO_TCP;
    assert(hook_func(NULL, &skb, &st) == NF_ACCEPT && events == 1);
    inner->protocol = IPPROTO_UDP;
    strcpy(dev.name, "wlan2");
    assert(hook_func(NULL, &skb, &st) == NF_ACCEPT && events == 1);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    if (!strcmp(argv[1], "policy")) check_policy();
    else if (!strcmp(argv[1], "command")) check_command();
    else if (!strcmp(argv[1], "flow")) check_flow();
    else if (!strcmp(argv[1], "bbr")) check_bbr();
    else if (!strcmp(argv[1], "icmp")) check_icmp();
    else return 2;
    return 0;
}
"""


class AnnibaleNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.binary = Path(temp.name) / 'network'
        source = cls.binary.with_suffix('.c')
        source.write_text(translation_unit())
        flags = ['-std=gnu11', '-Wall', '-Werror', '-O2', '-fno-strict-aliasing']
        if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
            flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                      '-fno-pie', '-no-pie']
        subprocess.run(['gcc', *flags, source, '-o', cls.binary], check=True)

    def check_case(self, case):
        result = subprocess.run([self.binary, case], capture_output=True, text=True,
                                cwd=self.binary.parent)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_uid_policy_and_rollback(self):
        self.check_case('policy')

    def test_minet_command_and_wire_format(self):
        self.check_case('command')

    def test_ipv4_and_ipv6_ports(self):
        self.check_case('flow')

    def test_legacy_and_os4_rtt(self):
        self.check_case('bbr')

    def test_icmp_quotes(self):
        self.check_case('icmp')


if __name__ == '__main__':
    unittest.main()
