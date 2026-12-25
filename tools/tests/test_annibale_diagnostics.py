# SPDX-License-Identifier: GPL-2.0-only
"""Run the production diagnostic parsers and watchdog helpers with GCC.

Set ANNIBALE_HOST_SANITIZE=1 to enable undefined-behavior checks.
These tests do not load drivers or send signals on the host.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "xiaomi/monitor/annibale"


def section(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def run_c(fixture):
    flags = ["-std=gnu11", "-O2", "-Wall", "-Werror"]
    if os.environ.get("ANNIBALE_HOST_SANITIZE") == "1":
        flags += ["-fsanitize=undefined", "-fno-sanitize-recover=all"]
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "test"
        subprocess.run(["gcc", *flags, "-x", "c", "-", "-o", exe],
                       input=fixture, text=True, check=True)
        subprocess.run([exe], check=True, timeout=15)


def hang_helpers():
    src = BASE / "hangdetect"
    driver = (src / "hangdetect.c").read_text()
    header = (src / "hang_detect.h").read_text()
    return (HANG_HOST +
            section(header, "#define HD_INTER", "#endif") +
            section(driver, "#define MAX_WATCH_NAMES", "static DEFINE_MUTEX") +
            section(driver, "static int update_names(", "/* The Xiaomi allowlist") +
            section(driver, "static int monitor_hang_kick(", "static void monitor_tick("))


class AnnibaleDiagnosticsTests(unittest.TestCase):
    def test_process_monitor_filters(self):
        src = BASE / "process_monitor"
        tasks = (src / "d_task.c").read_text()
        signals = (src / "sig_record.c").read_text()
        run_c(MONITOR_HOST +
              section(tasks, "#define DTASK_MAX_ITEMS", "static DEFINE_MUTEX") +
              section(tasks, "static int parse_rule(", "static int rules_show(") +
              section(tasks, "static const struct task_rule *find_rule", "/* Observe") +
              section(signals, "static const char * const sig_tab", "static unsigned long sig_map") +
              section(signals, "static int parse_signals(", "static ssize_t monitor_list_write(") +
              MONITOR_TEST)

    def test_hangdetect_ioctl_countdown_and_names(self):
        run_c(hang_helpers() + HANG_TEST)

    def test_disarmed_monitor_has_no_periodic_work(self):
        driver = (BASE / "hangdetect/hangdetect.c").read_text()
        run_c(hang_helpers() + TIMER_HOST +
              section(driver, "static void update_timer_locked(", "static __poll_t monitor_hang_poll") +
              TIMER_TEST)


MONITOR_HOST = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdio.h>
#include <limits.h>
#include <errno.h>
#include <ctype.h>
#include <string.h>
#define TASK_COMM_LEN 16
#define ARRAY_SIZE(x) (sizeof(x)/sizeof(x[0]))
#define BIT(n) (1UL << (n))
#define str_has_prefix(a,b) (!strncmp(a,b,strlen(b)))
static char *strim(char *s) {
    while (isspace(*s)) s++;
    size_t n=strlen(s);
    while(n>0 && isspace(s[n-1])) s[--n]='\0';
    return s;
}
static void strscpy(char *s,const char *input,size_t n){
    assert(strlen(input)<n);
    strcpy(s,input);
}
static int kstrtouint(const char *s,int base,unsigned int *out){
    char *end;
    unsigned long v=strtoul(s,&end,base);
    if (end==s || *end || v>UINT_MAX) return -EINVAL;
    *out=v;
    return 0;
}
'''

MONITOR_TEST = r'''
static int apply(struct task_rules *r, const char *expr, bool exclusion){
    struct task_rules next=*r;
    char *tmp=strdup(expr);
    int ret=parse_rules(tmp,&next,exclusion);
    if (!ret) *r=next;
    free(tmp);
    return ret;
}
int main(void){
    struct task_rules r={};
    assert(!apply(&r," system_server , , 120\n,RenderThread,15\n",false));
    assert(r.count==2);
    assert(find_rule(&r,"system_server","main")->timeout==120);
    assert(find_rule(&r,"com.other","RenderThread:2")->timeout==15);
    assert(!find_rule(&r,"other","main"));
    assert(!apply(&r,"addition\napp,thread,1\n",false));
    assert(r.count==3);
    const char *bad[]={"",",,1","a,b","a,b,121","a,b,-1","a,b,0","a,b,1,2",
        "addition\nvalid,,2\ninvalid","clean\ngarbage","1234567890123456,,2","broken"};
    for(int i=0;i<ARRAY_SIZE(bad);i++) {
        assert(apply(&r,bad[i],false)<0);
        assert(r.count==3);
    }
    while(r.count<20) assert(!apply(&r,"addition\na,,1",false));
    assert(apply(&r,"addition\na,,1",false)==-ENOSPC);
    assert(r.count==20);
    assert(!apply(&r,"clean\n",false) && r.count==0);
    assert(!apply(&r,"ignore_process\n,ignore_thread\n",true));
    assert(find_rule(&r,"ignore_process","main"));
    assert(find_rule(&r,"application","ignore_thread"));
    char ok[]="SIGSTOP,SIGKILL,SIGSYS\n", badsig[]="SIGSTOP,NOT_A_SIGNAL", empty[]=",";
    unsigned long mask=0;
    assert(!parse_signals(ok,&mask) && mask==(BIT(9)|BIT(19)|BIT(31)));
    assert(parse_signals(badsig,&mask)<0 && mask==(BIT(9)|BIT(19)|BIT(31)));
    assert(parse_signals(empty,&mask)<0);
    puts("PASS process_monitor signal mask, D-task filters, rollback, capacity and timeout bounds");
}
'''

HANG_HOST = r'''
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <sys/ioctl.h>
typedef int64_t s64;
#define TASK_COMM_LEN 16
#define DIV_ROUND_UP(a,b) (((a)+(b)-1)/(b))
#define max_t(type,a,b) ((type)(a) > (type)(b) ? (type)(a) : (type)(b))
static void strscpy(char *s,const char *in,size_t n){
    assert(strlen(in) < n);
    strcpy(s,in);
}
'''

HANG_TEST = r'''
int main(void){
    struct hang_state s={};
    assert(HANG_KICK==0x8004700a && HANG_SET_SF_STATE==0x8008700c &&
        HANG_GET_SF_STATE==0x4008700d && HANG_ADD_WHITE_LIST==0x80107013 &&
        HANG_DEL_WHITE_LIST==0x80107014);
    assert(!advance_countdown(&s) && !s.ready);
    assert(monitor_hang_kick(&s,-1)==-EINVAL);
    assert(!monitor_hang_kick(&s,1) && s.remaining==3);
    assert(!advance_countdown(&s) && !s.ready);
    assert(!advance_countdown(&s) && s.ready);
    assert(!advance_countdown(&s) && !s.remaining);
    assert(advance_countdown(&s) && !s.enabled);
    assert(!advance_countdown(&s));
    assert(!monitor_hang_kick(&s,91) && s.remaining==4 && !s.ready);
    assert(!monitor_hang_kick(&s,INT_MAX) && s.remaining==71582789);
    assert(!monitor_hang_kick(&s,0) && !s.enabled && !s.ready);
    assert(update_names(&s,"",true)==-EINVAL);
    for(int i=0;i<MAX_WATCH_NAMES;i++) {
        char name[16];
        snprintf(name,sizeof(name),"app%d",i);
        assert(!update_names(&s,name,true));
        assert(!update_names(&s,name,true));
        assert(s.nr_names==i+1);
    }
    assert(update_names(&s,"last",true)==-ENOSPC);
    assert(!update_names(&s,"app3",false));
    assert(!update_names(&s,"app3",false));
    assert(!update_names(&s,"last",true));
    assert(!strcmp(s.names[3],"app31"));
    puts("PASS hangdetect ioctl values, poll warning, timeout, re-kick, disable, name limits and duplicate handling");
}
'''

TIMER_HOST = r'''
struct work_struct { int unused; };
static struct hang_state state;
static unsigned long jiffies, grace_deadline, delay_seen;
static unsigned int queued, cancelled, wakes, expiries;
#define HZ 100UL
#define lockdep_assert_held(x) ((void)0)
#define time_before(a,b) ((long)((a)-(b)) < 0)
#define queue_delayed_work(queue,work,delay) do { queued++; delay_seen=(delay); } while (0)
#define cancel_delayed_work(work) do { cancelled++; } while (0)
#define mutex_lock(x) ((void)0)
#define mutex_unlock(x) ((void)0)
#define names_present(x) (true)
#define wake_up_interruptible_poll(x,mask) do { wakes++; } while (0)
#define pr_warn_ratelimited(msg) do { expiries++; } while (0)
'''

TIMER_TEST = r'''
int main(void)
{
    (void)update_names;
    grace_deadline = 120 * HZ;
    jiffies = HZ;
    update_timer_locked();
    assert(cancelled == 1 && queued == 0);
    monitor_tick(NULL);
    assert(!queued);
    assert(!monitor_hang_kick(&state, 90));
    update_timer_locked();
    assert(queued == 1 && delay_seen == 119 * HZ);
    jiffies = grace_deadline;
    monitor_tick(NULL);
    assert(queued == 2 && delay_seen == 30 * HZ && !wakes);
    monitor_tick(NULL);
    assert(queued == 3 && wakes == 1);
    monitor_tick(NULL);
    assert(queued == 4);
    monitor_tick(NULL);
    assert(expiries == 1 && queued == 4 && !state.enabled);
    assert(!monitor_hang_kick(&state, 240));
    update_timer_locked();
    assert(queued == 5);
    assert(!monitor_hang_kick(&state, 0));
    update_timer_locked();
    monitor_tick(NULL);
    assert(queued == 5 && cancelled == 2);
    state.enabled = true;
    state.unloading = true;
    monitor_tick(NULL);
    assert(queued == 5);
    return 0;
}
'''


if __name__ == "__main__":
    unittest.main()
