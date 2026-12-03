/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/types.h>

typedef uint64_t u64;
typedef int raw_spinlock_t;
struct file { int fd; };
struct inode { int minor; };
struct device_attribute { int index; };
struct device { int id; };
struct class { int id; };
struct timer_list { bool pending, shutdown; unsigned long expires; };
#include "micam_layout.inc"
#define __init
#define __exit
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define mult_frac(x, n, d) (((x) / (d)) * (n) + ((x) % (d)) * (n) / (d))
static u64 mul_u64_u64_div_u64(u64 a, u64 b, u64 d)
{
	assert(d);
	return (unsigned __int128)a * b / d;
}

enum { nr_cpu_ids = 3 };
static int current_cpu, spin_depth, mutex_depth, pin_reads[nr_cpu_ids];
static bool amu[nr_cpu_ids];
static u64 regs[nr_cpu_ids][2];
static struct micam_cpu_state micam_state[nr_cpu_ids];
static struct micam_amu_data micam_amu_data[nr_cpu_ids];
static unsigned int mem_stall_pct_max = 60, mem_stall_delta_mult = 1000;
static bool micam_enabled, micam_online;
static struct timer_list micam_watchdog;
static struct class *micam_class;
static int micam_major;
#define per_cpu(name, i) (name[i])
#define raw_spin_lock_init(p) (*(p) = 0)
#define raw_spin_lock_irqsave(p, flags) do { (flags) = 0; assert(spin_depth++ == 0 && !(*(p))++); } while (0)
#define raw_spin_unlock_irqrestore(p, flags) do { (void)(flags); assert(spin_depth-- == 1 && (*(p))-- == 1); } while (0)
#define mutex_lock(p) assert(!mutex_depth++)
#define mutex_unlock(p) assert(mutex_depth-- == 1)
#define raw_smp_processor_id() (current_cpu)
#define cpu_possible(cpu) ((cpu) != 2)
#define for_each_possible_cpu(cpu) for ((cpu) = 0; (cpu) < 2; (cpu)++)
#define IS_ENABLED(option) 1
#define ID_AA64PFR0_EL1_AMU_SHIFT 44
#define read_cpuid(reg) (((u64)amu[current_cpu]) << 44)
#define SYS_AMEVCNTR0_MEM_STALL 0
#define SYS_AMEVCNTR0_CORE_EL0 1
static u64 read_sysreg_s(unsigned int i)
{
	assert(spin_depth == 1 && amu[current_cpu]);
	pin_reads[current_cpu]++;
	return regs[current_cpu][i];
}
#define trace_camsched_read_amu_counter(...) ((void)0)
#define trace_camsched_calibrate_cpu_cycles(...) ((void)0)

#define jiffies 50UL
#define msecs_to_jiffies(ms) ((ms) / 4)
static bool run_old_callback;
static void (*expires)(struct timer_list *t);
static void timer_setup(struct timer_list *t, void (*fn)(struct timer_list *), int flags)
{
	*t = (struct timer_list){ 0 }; expires = fn;
}
static void mod_timer(struct timer_list *t, unsigned long until)
{
	assert(!t->shutdown && mutex_depth == 1); t->expires = until; t->pending = true;
}
static void del_timer_sync(struct timer_list *t)
{
	assert(mutex_depth == 1);
	if (run_old_callback && t->pending)
		expires(t);
	run_old_callback = false; t->pending = false;
}
static void timer_shutdown_sync(struct timer_list *t)
{
	assert(!micam_online); t->pending = false; t->shutdown = true;
}
static int kstrtoint(const char *s, int base, int *val)
{
	char *end;
	long l = strtol(s, &end, base);
	if (*end || end == s) return -EINVAL;
	if (l > INT_MAX || l < INT_MIN) return -ERANGE;
	*val = l; return 0;
}
static int kstrtouint(const char *s, int base, unsigned int *val)
{
	int i, ret = kstrtoint(s, base, &i);
	if (ret || i < 0) return ret ? ret : -EINVAL;
	*val = i; return 0;
}

static int fail_step, chrdev, class_refs, node_refs, hook_refs, micam_fops, micam_groups;
static struct class cls;
static struct device dev;
#define MKDEV(major, minor) (((major) << 8) | (minor))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define PTR_ERR(p) ((int)(intptr_t)(p))
static int register_chrdev(int n, const char *s, void *f)
{ assert(!strcmp(s, "micam") && !chrdev); if (fail_step == 1) return -EIO; chrdev++; return 10; }
static void unregister_chrdev(int major, const char *s)
{ assert(major == 10 && !class_refs && !node_refs && chrdev == 1); chrdev--; }
static struct class *class_create(const char *s)
{ if (fail_step == 2) return (void *)(intptr_t)-ENOMEM; class_refs++; return &cls; }
static void class_destroy(struct class *c)
{ assert(!node_refs && c == &cls && class_refs == 1); class_refs--; }
static struct device *device_create_with_groups(struct class *c, void *p, int devnum, void *data,
					       int groups, const char *name)
{
	assert(c == &cls && class_refs && devnum == MKDEV(10, 0) && !strcmp(name, "mi_cam_sched"));
	if (fail_step == 3) return (void *)(intptr_t)-EBUSY;
	node_refs++; return &dev;
}
static void device_destroy(struct class *c, int devnum)
{ assert(!hook_refs && micam_watchdog.shutdown && node_refs == 1); node_refs--; }
static void register_micam_cpu_cycles_calibration_hook(u64 (*cb)(u64, int, u64))
{ assert(cb && node_refs && !hook_refs); hook_refs++; }
static void unregister_micam_cpu_cycles_calibration_hook(void)
{ assert(!micam_online && hook_refs == 1); hook_refs--; }

#include "micam_under_test.inc"

int main(void)
{
	u64 pct, raw = UINT64_MAX;
	assert(MI_CAM_SCHED_ENABLE == 0xf000 && MI_CAM_SCHED_DISABLE == 0xf001);
	assert(MI_CAM_SCHED_SET_WDOG == 0xf004 && MI_CAM_SCHED_WRITE == 0x4004f002 &&
	       MI_CAM_SCHED_READ == 0x8004f003);
	assert(sizeof(struct micam_amu_data) == 48);
	for (fail_step = 1; fail_step <= 3; fail_step++) {
		int want[] = { 0, -EIO, -ENOMEM, -EBUSY };
		assert(mi_camera_init() == want[fail_step]);
		assert(!chrdev && !class_refs && !node_refs && !hook_refs && !micam_online);
		assert(micam_open(NULL, NULL) == -ENODEV);
	}
	fail_step = 0; assert(!mi_camera_init() && micam_online && !micam_open(NULL, NULL));
	assert(!micam_ioctl(NULL, MI_CAM_SCHED_WRITE, 1) && !micam_ioctl(NULL, MI_CAM_SCHED_READ, 1));
	assert(micam_ioctl(NULL, 0xf005, 0) == -EINVAL);
	assert(!micam_ioctl(NULL, MI_CAM_SCHED_SET_WDOG, 0) && !micam_enabled);
	assert(!micam_ioctl(NULL, MI_CAM_SCHED_ENABLE, 0) && micam_enabled);
	assert(micam_watchdog.expires == 1300 && micam_watchdog.pending);
	run_old_callback = true;
	assert(!micam_ioctl(NULL, MI_CAM_SCHED_ENABLE, 0) && micam_enabled);
	expires(&micam_watchdog);
	assert(!micam_enabled);
	assert(!micam_ioctl(NULL, MI_CAM_SCHED_DISABLE, 0) && !micam_watchdog.pending);

	amu[0] = true; regs[0][0] = 7; regs[0][1] = 100;
	assert(micam_calibrate_cpu_cycles(17, 0, 1200) == 1200); /* disabled baseline */
	assert(!micam_ioctl(NULL, MI_CAM_SCHED_ENABLE, 0));
	regs[0][0] = 8; regs[0][1] = 120;
	assert(micam_calibrate_cpu_cycles(18, 0, 1200) == 600);
	assert(micam_calibrate_cpu_cycles(18, 0, 1200) == 600 && pin_reads[0] == 4);
	regs[0][1] = 120; regs[0][0] = 9;
	assert(micam_calibrate_cpu_cycles(19, 0, 1200) == 1200); /* cycles delta == 0 */
	regs[0][1] = 140; regs[0][0] = 11;
	assert(micam_calibrate_cpu_cycles(20, 0, 1200) == 480);
	current_cpu = 1; /* incapable CPU may account CPU0 without touching AMU locally */
	assert(micam_calibrate_cpu_cycles(21, 0, 1200) == 480 && !pin_reads[1]);
	assert(micam_calibrate_cpu_cycles(21, 1, 1200) == 1200);
	assert(micam_calibrate_cpu_cycles(21, 2, 1200) == 1200);
	assert(micam_calibrate_cpu_cycles(21, -1, 1200) == 1200);
	assert(micam_scale_cycles(raw, raw - 1, raw, INT_MAX, 100, &pct) == 0 && pct == 100);
	assert(micam_scale_cycles(raw, 1, 2, 100, 100, &pct) == raw - raw / 2 && pct == 50);
	assert(micam_scale_cycles(raw, 20, 10, 1000, 60, &pct) == raw && pct == 0);
	assert(cam_memstall_max_pct_store(NULL, NULL, "101", 3) == -ERANGE && mem_stall_pct_max == 60);
	assert(cam_memstall_max_pct_store(NULL, NULL, "30", 2) == 2 && mem_stall_pct_max == 30);
	assert(cam_memstall_mult_store(NULL, NULL, "-1", 2) == -ERANGE && mem_stall_delta_mult == 1000);
	assert(!spin_depth && !mutex_depth);

	mi_cam_exit();
	assert(!chrdev && !class_refs && !node_refs && !hook_refs && !micam_enabled);
	assert(!micam_online && micam_watchdog.shutdown && !micam_watchdog.pending);
	puts("PASS: stock ioctl ABI, watchdog rearm, coherent AMU deltas, optional AMU, overflow and init/exit");
	return 0;
}
