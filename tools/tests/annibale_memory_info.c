// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
#define __init
#define __exit
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define READ_ONCE(x) (x)
#define PTR_ERR(p) ((long)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(p) (!(p) || IS_ERR(p))
#define ERR_PTR(n) ((void *)(long)(n))
#define MODULE_LICENSE(...)
#define MODULE_DESCRIPTION(...)
#define module_init(...)
#define module_exit(...)
#define DEVICE_ATTR_RO(n) struct device_attribute dev_attr_##n
#define sysfs_emit(p, ...) snprintf(p, 4096, __VA_ARGS__)
#define sysfs_emit_at(p, off, ...) snprintf((p) + (off), 4096 - (off), __VA_ARGS__)
#define seq_printf(s, ...) snprintf((s)->data + strlen((s)->data), 4096 - strlen((s)->data), __VA_ARGS__)
#define fls64(x) ((x) ? (64 - __builtin_clzll(x)) : 0)
#define QUERY_DESC_MAX_SIZE 255
enum desc_idn { QUERY_DESC_IDN_DEVICE, QUERY_DESC_IDN_STRING = 5,
	QUERY_DESC_IDN_GEOMETRY = 7, QUERY_DESC_IDN_HEALTH = 9 };
enum { DEVICE_DESC_PARAM_LEN, DEVICE_DESC_PARAM_TYPE, DEVICE_DESC_PARAM_DEVICE_TYPE,
	DEVICE_DESC_PARAM_DEVICE_CLASS, DEVICE_DESC_PARAM_DEVICE_SUB_CLASS, DEVICE_DESC_PARAM_PRTCL,
	DEVICE_DESC_PARAM_NUM_LU, DEVICE_DESC_PARAM_NUM_WLU, DEVICE_DESC_PARAM_BOOT_ENBL,
	DEVICE_DESC_PARAM_SPEC_VER = 16, DEVICE_DESC_PARAM_MANF_DATE = 18,
	DEVICE_DESC_PARAM_PRDCT_NAME = 21, DEVICE_DESC_PARAM_SN = 22,
	DEVICE_DESC_PARAM_MANF_ID = 24, DEVICE_DESC_PARAM_Q_DPTH = 33,
	DEVICE_DESC_PARAM_DEV_VER = 34, DEVICE_DESC_PARAM_PRDCT_REV = 42,
	GEOMETRY_DESC_PARAM_DEV_CAP = 4 };
enum { HEALTH_DESC_PARAM_LEN, HEALTH_DESC_PARAM_TYPE, HEALTH_DESC_PARAM_EOL_INFO,
	HEALTH_DESC_PARAM_LIFE_TIME_EST_A, HEALTH_DESC_PARAM_LIFE_TIME_EST_B };
enum { UFS_EVT_PA_ERR, UFS_EVT_DL_ERR, UFS_EVT_NL_ERR, UFS_EVT_TL_ERR,
	UFS_EVT_DME_ERR, UFS_EVT_AUTO_HIBERN8_ERR, UFS_EVT_FATAL_ERR,
	UFS_EVT_LINK_STARTUP_FAIL, UFS_EVT_RESUME_ERR, UFS_EVT_SUSPEND_ERR,
	UFS_EVT_DEV_RESET, UFS_EVT_HOST_RESET, UFS_EVT_ABORT, UFS_EVT_CNT };
#define UFSHCD_STATE_OPERATIONAL 2
struct seq_file { char data[4096]; };
struct attribute { int tag; };
struct device_attribute { struct attribute attr; };
struct attribute_group { const char *name; struct attribute **attrs; };
struct driver { const char *name; };
struct device { struct driver *driver; };
struct platform_device { struct device dev; };
struct device_node { int a; };
struct scsi_device { struct device sdev_gendev; };
struct host { int *host_lock; };
struct class { int dummy; };
struct proc_dir_entry { int dummy; };
struct ufs_hba {
	struct device *dev;
	struct scsi_device *ufs_device_wlun;
	struct host *host;
	int host_sem, shutting_down, is_sys_suspended, pm_op_in_progress, ufshcd_state;
	struct { struct { unsigned long long cnt; } event[UFS_EVT_CNT]; } ufs_stats;
};
static struct driver drv = { "ufshcd-qcom" };
static struct platform_device platform = { .dev.driver = &drv };
static struct scsi_device lun;
static struct host host;
static struct ufs_hba hba = { .dev = &platform.dev, .ufs_device_wlun = &lun,
	.host = &host, .ufshcd_state = UFSHCD_STATE_OPERATIONAL };
static struct device_node dt;
static int devrefs, locks, spin, pm, lu, nodes, cs, ds, ps, reads;
static int fail, bad_read, bad_type, short_desc, serial_alias, odd, long_name;
static u64 sectors;
static u16 get_unaligned_be16(u8 *buf) { return (buf[0] << 8) | buf[1]; }
static u64 get_unaligned_be64(u8 *buf)
{
	u64 n = 0;
	for (int i = 0; i < 8; ++i) n = (n << 8) | buf[i];
	return n;
}
static struct device_node *of_find_node_by_path(const char *p)
{
	if (fail == 1) return NULL;
	nodes++;
	return &dt;
}
static int of_property_read_u32(struct device_node *n, const char *name, u32 *out)
{
	if (fail == 2 || (fail == 15 && !strcmp(name, "ddr_size"))) return -EINVAL;
	*out = !strcmp(name, "ddr_size") ? 16 : 6;
	return 0;
}
static void of_node_put(struct device_node *np) { assert(nodes-- == 1); }
#define for_each_compatible_node(p, q, name) \
	for (p = of_find_node_by_path(name); p; of_node_put(p), p = NULL)
#define of_device_is_available(p) (fail != 3)
#define of_property_read_bool(p, prop) (fail == 4)
static struct platform_device *of_find_device_by_node(struct device_node *p)
{
	if (fail == 5) return NULL;
	devrefs++;
	return &platform;
}
static void put_device(struct device *d) { assert(devrefs-- == 1 && !locks); }
static int device_trylock(struct device *d) { return fail == 6 ? 0 : ++locks; }
static void device_unlock(struct device *d) { assert(locks-- == 1 && !hba.host_sem); }
static struct ufs_hba *platform_get_drvdata(struct platform_device *pdev) { return fail == 7 ? NULL : &hba; }
static int down_trylock(int *n) { if (fail == 8) return 1; assert(!(*n)++); return 0; }
static void up(int *n) { assert(!lu && !pm && (*n)-- == 1); }
#define spin_lock_irqsave(l, f) do { (f) = 1; assert(!spin++); } while (0)
#define spin_unlock_irqrestore(l, f) do { assert((f) == 1 && spin-- == 1); } while (0)
static int scsi_device_get(struct scsi_device *l)
{
	assert(spin && l == &lun);
	if (fail == 9) return -ENODEV;
	lu++;
	return 0;
}
static void scsi_device_put(struct scsi_device *l) { assert(!spin && !pm && lu-- == 1); }
static int pm_runtime_resume_and_get(struct device *d)
{
	assert(!spin && lu && d == &lun.sdev_gendev);
	if (fail == 10) return -EIO;
	if (fail == 16) hba.ufshcd_state = 1;
	if (fail == 17) hba.ufs_device_wlun = NULL;
	pm++;
	return 0;
}
static void pm_runtime_put(struct device *d) { assert(pm-- == 1); }
#define kmalloc(n, f) (fail == 11 ? NULL : malloc(n))
#define kfree free
static int ufshcd_read_desc_param(struct ufs_hba *h, enum desc_idn id, u8 index, int off, u8 *p, u8 size)
{
	assert(h == &hba && h->host_sem && lu && pm && !spin && locks);
	assert(off == 0 && size == 255 && index != 3);
	if (++reads == bad_read) return -EIO;
	p[1] = bad_type ? 99 : id;
	if (id == QUERY_DESC_IDN_DEVICE) {
		p[0] = 43; p[21] = serial_alias ? 3 : 1; p[22] = 3; p[42] = 2;
		p[24] = 1; p[25] = 0xce;
	} else if (id == QUERY_DESC_IDN_GEOMETRY) {
		p[0] = 12;
		for (int i = 0; i < 8; ++i) p[11-i] = sectors >> (8*i);
	} else if (id == QUERY_DESC_IDN_STRING) {
		p[0] = long_name ? 254 : odd ? 5 : 8;
		for (int i = 3; i < p[0]; i += 2) p[i] = i == 7 ? ' ' : index == 1 ? 'X' : 'Y';
	} else {
		assert(id == QUERY_DESC_IDN_HEALTH);
		p[0] = 5; p[2] = 1; p[3] = 3; p[4] = 4;
	}
	if (short_desc) p[0] = 2;
	return 0;
}
static struct class cls;
static struct device classdev;
static struct proc_dir_entry entry;
static struct class *class_create(const char *s)
{
	if (fail == 12) return ERR_PTR(-EBUSY);
	cs++; return &cls;
}
static struct device *device_create_with_groups(struct class *c, void *p, int id, void *ctx,
					       const struct attribute_group **g, const char *n)
{
	assert(cs && g[0] && g[1] && !g[2]);
	if (fail == 13) return ERR_PTR(-EEXIST);
	ds++; return &classdev;
}
static struct proc_dir_entry *proc_create_single(const char *name, int mode, void *p,
						int (*show)(struct seq_file *, void *))
{
	assert(ds && mode == 0444 && show);
	if (fail == 14) return NULL;
	ps++; return &entry;
}
static void proc_remove(struct proc_dir_entry *p) { assert(ps-- && p == &entry); }
static void device_unregister(struct device *d) { assert(!ps && ds-- && d == &classdev); }
static void class_destroy(struct class *c) { assert(!ds && cs-- && c == &cls); }

/* DRIVER */

static void balanced(void)
{
	assert(!devrefs && !nodes && !spin && !locks && !pm && !lu && !hba.host_sem);
}
int main(void)
{
	char buf[4096] = {};
	struct seq_file seq = {};
	sectors = 256ULL << 21;
	for (fail = 12; fail <= 14; ++fail) {
		assert(mi_memory_init() < 0);
		assert(!cs && !ds && !ps);
	}
	fail = 0;
	assert(!mi_memory_init() && !reads);
	assert(ddr_vendor_show(NULL, NULL, buf) > 0 && !strcmp(buf, "SKHYNIX\n"));
	assert(ddr_size_show(NULL, NULL, buf) > 0 && !strcmp(buf, "16\n"));
	assert(!strcmp(ddr_name(0x101), "UNKNOWN"));
	assert(mv_show(&seq, NULL) == 0 && !strcmp(seq.data, "D: 0x06 16\nU: 0x01ce 256 XX YY\n"));
	balanced();
	for (fail = 2; fail <= 15; fail += 13) {
		seq.data[0] = 0;
		assert(ddr_size_show(NULL, NULL, buf) == -ENODATA);
		assert(!mv_show(&seq, NULL) && !strcmp(seq.data, "U: 0x01ce 256 XX YY\n"));
		balanced();
	}
	for (fail = 16; fail <= 17; ++fail) {
		reads = 0;
		assert(mv_show(&seq, NULL) == -EAGAIN && !reads);
		hba.ufshcd_state = UFSHCD_STATE_OPERATIONAL;
		hba.ufs_device_wlun = &lun;
		balanced();
	}
	for (fail = 1; fail <= 11; fail++) {
		if (fail == 2) continue;
		assert(mv_show(&seq, NULL) < 0); balanced();
	}
	fail = 0;
	for (bad_read = 1; bad_read <= 4; ++bad_read) {
		reads = 0; seq.data[0] = 0;
		assert(mv_show(&seq, NULL) == -EIO && !seq.data[0]); balanced();
	}
	bad_read = 0;
#define REJECT(field, bad, good) do { field = bad; assert(mv_show(&seq, NULL) < 0); balanced(); field = good; } while (0)
	REJECT(hba.ufs_device_wlun, NULL, &lun);
	REJECT(hba.ufs_device_wlun, ERR_PTR(-ENOMEM), &lun);
	REJECT(hba.dev, NULL, &platform.dev);
	REJECT(hba.shutting_down, 1, 0);
	REJECT(hba.is_sys_suspended, 1, 0);
	REJECT(hba.pm_op_in_progress, 1, 0);
	REJECT(hba.ufshcd_state, 1, UFSHCD_STATE_OPERATIONAL);
	REJECT(drv.name, "wrong-driver", "ufshcd-qcom");
	REJECT(platform.dev.driver, NULL, &drv);
	REJECT(bad_type, 1, 0);
	REJECT(odd, 1, 0);
	REJECT(long_name, 1, 0);
	REJECT(serial_alias, 1, 0);
	REJECT(short_desc, 1, 0);
	REJECT(sectors, 0, 1);
	REJECT(sectors, UINT64_MAX, 1);
	sectors = (256ULL << 21) + 1;
	assert(!mv_show(&seq, NULL) && strstr(seq.data, "0x01ce 512 "));
	assert(dump_health_desc_show(NULL, NULL, buf) > 0 && strstr(buf, "bDeviceLifeTimeEstB = 0x4"));
	assert(dump_device_desc_show(NULL, NULL, buf) > 0 && strstr(buf, "wManufacturerID = 0x1ce"));
	short_desc = 1;
	assert(dump_health_desc_show(NULL, NULL, buf) == -EPROTO);
	reads = 0;
	hba.ufs_stats.event[UFS_EVT_HOST_RESET].cnt = 9;
	assert(show_hba_show(NULL, NULL, buf) > 0 && strstr(buf, "host_reset_cnt = 9") && !reads);
	balanced();
	mi_memory_exit();
	assert(!cs && !ds && !ps);
	return 0;
}
