// SPDX-License-Identifier: GPL-2.0-only
/* Host substitutes for the controller, kernel IRQ and input, and Xiaomi panel. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>

typedef uint8_t u8;
typedef uint16_t u16, __le16;
typedef uint32_t u32;
typedef uint64_t u64;
#define GOODIX_MAX_TOUCH 10
#define MAX_CMD_DATA_LEN 10
#define MAX_CMD_BUF_LEN 16
#define TOUCH_FOD_SUPPORT
#define TOUCH_THP_SUPPORT
struct goodix_pen_data { int unused; };
#include "types.inc"

enum {
	TOUCH_ID, IC_TYPE_BERLIN_D, GOODIX_BUS_TYPE_SPI, TS_TOUCH, TS_RELEASE,
	CHECKSUM_MODE_U8_LE, CONFIG_TYPE_NORMAL, CORE_MODULE_PROB_SUCCESS,
	CORE_MODULE_REMOVED, PANEL_EVENT_NOTIFICATION_PRIMARY,
	PANEL_EVENT_NOTIFIER_CLIENT_PRIMARY_TOUCH, MT_TOOL_FINGER, BTN_INFO,
	BTN_TOUCH, BTN_TOOL_FINGER, ABS_MT_POSITION_X, ABS_MT_POSITION_Y,
	ABS_MT_WIDTH_MAJOR, ABS_MT_WIDTH_MINOR, Touch_Fod_Enable,
	GOODIX_NORMAL_RESET_DELAY_MS = 100, GOODIX_CMD_FRAMEDATA = 0x90,
	GOODIX_CMD_TOUCHDATA = 0x91, GOODIX_SLEEP_CMD = 0x84
};
#define ts_info(...) ((void)0)
#define ts_warn(...) ((void)0)
#define ts_err(...) ((void)0)
#define ts_debug(...) ((void)0)
#define atomic_read(ptr) (*(ptr))
#define atomic_set(ptr, val) (*(ptr) = (val))
#define atomic_cmpxchg(ptr, cmp, val) __sync_val_compare_and_swap(ptr, cmp, val)
#define unlikely(x) (x)
#define mutex_lock(ptr) assert(!(*(ptr))++)
#define mutex_unlock(ptr) assert(--(*(ptr)) == 0)
#define init_completion(ptr) (*(ptr) = 1)
#define __test_and_set_bit(i, ptr) (__sync_fetch_and_or(ptr, 1UL << (i)) & (1UL << (i)))
#define __test_and_clear_bit(i, ptr) (__sync_fetch_and_and(ptr, ~(1UL << (i))) & (1UL << (i)))
#define le16_to_cpup(ptr) (((u8 *)(ptr))[0] | (((u8 *)(ptr))[1] << 8))
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define to_delayed_work(ptr) container_of(ptr, struct delayed_work, work)
#define HZ 100
#define GOODIX_THP_FRAME_SIZE 8

struct work_struct { int pending; };
struct delayed_work { struct work_struct work; };
struct input_dev { int mutex, slot, x, y, fingers, touch, tool, syncs; };
struct goodix_ts_core;
struct goodix_ts_esd {
	bool irq_status;
	int esd_on, esd_notifier;
	struct delayed_work esd_work;
	struct goodix_ts_core *ts_core;
};
struct goodix_ic_info_misc { u32 touch_data_addr, frame_data_addr; };
struct goodix_ic_info { struct goodix_ic_info_misc misc; };
struct goodix_ts_hw_ops {
	int (*read_version)(struct goodix_ts_core *, struct goodix_fw_version *);
	int (*get_ic_info)(struct goodix_ts_core *, struct goodix_ic_info *);
	int (*send_cmd)(struct goodix_ts_core *, struct goodix_ts_cmd *);
	int (*irq_enable)(struct goodix_ts_core *, bool);
	int (*reset)(struct goodix_ts_core *, int);
	int (*read_flash)(struct goodix_ts_core *, u32, u8 *, u32);
	int (*read)(struct goodix_ts_core *, u32, u8 *, u32);
	int (*resume)(struct goodix_ts_core *);
	int (*suspend)(struct goodix_ts_core *);
	int (*esd_check)(struct goodix_ts_core *);
	int (*after_event_handler)(struct goodix_ts_core *);
};
struct bus { int ic_type, bus_type, dev; };
struct goodix_ts_core {
	int init_stage, enable_touch_raw, sync_mode, pm_resume_completion;
	int irq, irq_enabled, suspended, core_mutex, eventsdata, fod_finger;
	int fod_down_before_suspend, fingerprint_authstate, super_wallpaper, palm_status;
	unsigned long touch_id;
	struct { const char *fw, *cfg_bin, *thp_config_name;
		int panel_max_x, panel_max_y, super_resolution_factor;
		int reset_gpio, iovdd_gpio, avdd_gpio; } board_data;
	struct regulator *avdd, *iovdd;
	struct goodix_ts_hw_ops *hw_ops;
	struct goodix_ic_info ic_info;
	struct goodix_fw_version fw_version;
	struct goodix_ts_esd ts_esd;
	struct input_dev *input_dev;
	struct bus *bus;
};
struct goodix_ts_core *goodix_core_data;
static struct { struct goodix_ts_core *core_data; } goodix_modules;
static int core_module_prob_sate;
static bool recovery_coords;
struct irq_desc { int depth; };
struct hardware_param { int x_resolution, y_resolution, super_resolution_factor, frame_data_page_size; };
struct hardware_operation { int (*ic_resume_suspend)(bool, u8); int (*enable_touch_raw)(int); };
static struct hardware_param hardware_param;
static struct hardware_operation hardware_operation;
typedef struct { struct hardware_operation hardware_operation; } xiaomi_touch_driver_param_t;
static xiaomi_touch_driver_param_t panel;

enum fault {
	OK, LOCKDOWN, VERSION, INFO, FLASH, BAD_PID, NO_ROM, NO_PATCH, SENSOR,
	RAW, COORD, STAGE2, PANEL, RESUME, SLEEP, RESET, ESD, READ
};
static struct {
	enum fault fault;
	struct irq_desc irq;
	struct input_dev input;
	bool registered, notifier, in_irq;
	int commands, cycles, restored, masks, drained, config, ack, pid_reads, raw_reads;
	u8 frame[8 + 8 * GOODIX_MAX_TOUCH + 2 + 8];
} host;
#define irq_to_desc(index) (&host.irq)
static void disable_irq_nosync(int irq) { assert(host.irq.depth++ == 0); host.masks++; }
static void enable_irq(int irq)
{
	assert(host.registered && goodix_core_data->input_dev && !goodix_core_data->enable_touch_raw);
	assert(goodix_core_data->init_stage == CORE_INIT_STAGE2 && host.restored);
	assert(--host.irq.depth == 0);
}
static void synchronize_irq(int irq) { assert(!host.in_irq && host.irq.depth); host.drained++; }
static int goodix_ts_get_lockdown_info(struct goodix_ts_core *cd) { return host.fault == LOCKDOWN ? -EIO : 0; }
static int goodix_match_panel(struct goodix_ts_core *cd) { return 0; }
static int version(struct goodix_ts_core *cd, struct goodix_fw_version *ver)
{
	memcpy(ver->patch_pid, host.fault == NO_PATCH ? "NOCODE00" : "9916KABC", 8);
	memcpy(ver->rom_pid, host.fault == NO_ROM ? "NOCODE" : "BERLIN", 6);
	ver->sensor_id = host.fault == SENSOR ? 2 : 1;
	return host.fault == VERSION ? -EIO : 0;
}
static int info(struct goodix_ts_core *cd, struct goodix_ic_info *ic)
{
	ic->misc.touch_data_addr = 0x1000;
	return host.fault == INFO ? -EIO : 0;
}
static int pid_read(struct goodix_ts_core *cd, u32 addr, u8 *out, u32 len)
{
	assert(addr == 0x1f031 && len == 8);
	host.pid_reads++;
	memcpy(out, host.fault == BAD_PID ? "OTHERABC" : "9916KABC", 8);
	return host.fault == FLASH ? -EIO : 0;
}
static int command(struct goodix_ts_core *cd, struct goodix_ts_cmd *cmd)
{
	if (recovery_coords)
		assert(host.irq.depth == 1 || host.in_irq);
	host.commands++;
	if (cmd->cmd == 0x84) {
		assert(cmd->len == 4 && cd->suspended);
		return host.fault == SLEEP ? -EIO : 0;
	}
	if (cmd->cmd == 0x90) {
		assert(cmd->len == 6 && cmd->data[0] == 2 && cmd->data[1] <= 1);
		assert(!recovery_coords || !cmd->data[1]);
		host.restored = 0;
		return host.fault == RAW ? -EIO : 0;
	}
	assert(cmd->cmd == 0x91 && cmd->len == 5 && !cmd->data[1]);
	if (recovery_coords)
		assert(cmd->data[0] == 0x81);
	if (host.fault == COORD)
		return -EIO;
	host.restored = 1;
	return 0;
}
static int reset(struct goodix_ts_core *cd, int delay) { return host.fault == RESET ? -EIO : 0; }
static int resume(struct goodix_ts_core *cd) { return host.fault == RESUME ? -EIO : 0; }
static int check(struct goodix_ts_core *cd) { return host.fault == ESD ? -EIO : 0; }
static int ack(struct goodix_ts_core *cd) { host.ack++; return 0; }
static int frame_read(struct goodix_ts_core *cd, u32 addr, u8 *out, u32 count)
{
	u32 offset = addr - cd->ic_info.misc.touch_data_addr;
	assert(offset + count <= sizeof(host.frame));
	if (offset && host.fault == READ)
		return -EIO;
	memcpy(out, host.frame + offset, count);
	return 0;
}
static void input_mt_slot(struct input_dev *dev, int n) { dev->slot = n; }
static void input_mt_report_slot_state(struct input_dev *dev, int tool, bool on)
{
	if (on) dev->fingers |= 1 << dev->slot;
	else dev->fingers &= ~(1 << dev->slot);
}
static void input_report_abs(struct input_dev *dev, int code, int value)
{
	if (code == ABS_MT_POSITION_X) dev->x = value;
	if (code == ABS_MT_POSITION_Y) dev->y = value;
}
static void input_report_key(struct input_dev *dev, int code, int value)
{
	if (code == BTN_TOUCH) dev->touch = value;
	if (code == BTN_TOOL_FINGER) dev->tool = value;
}
static void input_sync(struct input_dev *dev) { dev->syncs++; }
#define input_mt_sync_frame(dev) ((void)0)
#define driver_get_touch_mode(id, mode) 0
#define update_fod_press_status(...) assert(0)
#define update_palm_sensor_value(...) assert(0)
#define goodix_parse_pen(pen, ...) ((void)(pen), assert(0))
struct tp_frame { u8 thp_frame[8]; u64 time_ns, frame_cnt; int fod_pressed; };
struct timespec64 { long tv_sec; };
struct rtc_time { int dummy; };
#define get_raw_data_base(id) (host.raw_reads++, NULL)
#define ktime_get_real_ts64(ts) ((ts)->tv_sec = 0)
#define timespec64_to_ns(ts) ((ts)->tv_sec)
#define rtc_time64_to_tm(t, tm) ((void)(tm))
#define notify_raw_data_update(...) assert(0)
#define goodix_send_ic_config(cd, type) (host.config++, 0)
static int goodix_ts_power_on(struct goodix_ts_core *cd) { host.cycles++; return 0; }
static int goodix_ts_power_off(struct goodix_ts_core *cd) { assert(host.irq.depth); return 0; }
#define goodix_ts_esd_off(cd) ((cd)->ts_esd.esd_on = 0)
#define goodix_ts_esd_on(cd) ((cd)->ts_esd.esd_on = 1)
#define goodix_ts_esd_init(cd) ((cd)->ts_esd.ts_core = (cd), goodix_ts_esd_on(cd))
#define goodix_ts_unregister_notifier(ptr) ((void)(ptr))
#define schedule_delayed_work(dwork, ticks) ((dwork)->work.pending++)
#define goodix_get_x_resolution() 1156
#define goodix_get_y_resolution() 2510
static int goodix_ts_stage2_init(struct goodix_ts_core *cd)
{
	assert(cd->pm_resume_completion && host.commands == 2 && host.restored);
	if (host.fault == STAGE2) return -ENOMEM;
	cd->input_dev = &host.input;
	return 0;
}
#define goodix_ts_pen_dev_remove(cd) ((void)0)
#define goodix_ts_input_dev_remove(cd) ((cd)->input_dev = NULL)
static int register_touch_panel(int dev, int id, struct hardware_param *param, struct hardware_operation *ops)
{
	assert(!param->frame_data_page_size && ops->ic_resume_suspend && !ops->enable_touch_raw);
	if (host.fault == PANEL) return -ENOMEM;
	host.registered = true;
	panel.hardware_operation = *ops;
	return 0;
}
#define unregister_touch_panel(id) (host.registered = false)
#define xiaomi_register_panel_notifier(...) (host.notifier = true)
#define xiaomi_unregister_panel_notifier(...) (host.notifier = false)
#define get_xiaomi_touch_driver_param(id) (host.registered ? &panel : NULL)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define sysfs_emit(buf, ...) sprintf(buf, __VA_ARGS__)
#define kstrtoint(buf, base, ptr) (sscanf(buf, "%d", ptr) != 1)
#define CREATE_ATTR(name, show, store) \
	static ssize_t show_##name(char *buf) show \
	static ssize_t store_##name(const char *buf, size_t count) store
static int is_enable_touchraw = 1;
struct regulator { int active, fail_on, fail_off; };
static int gpio_error, gpio_high[4], delay_ms;
static int regulator_enable(struct regulator *rail)
{
	if (rail->fail_on) return rail->fail_on;
	assert(!rail->active++);
	return 0;
}
static int regulator_disable(struct regulator *rail)
{
	assert(rail->active-- == 1);
	return rail->fail_off;
}
static int gpio_direction_output(int pin, int level)
{
	if (pin == gpio_error && level) return -EINVAL;
	gpio_high[pin] = level;
	return 0;
}
#define usleep_range(min, max) (delay_ms += (min) / 1000)
#define msleep(t) (delay_ms += (t))
#define brl_reset_after(cd) (host.fault == RESET ? -ETIMEDOUT : 0)
#include "driver.inc"

static struct goodix_ts_core device;
static struct bus bus;
static struct goodix_ts_hw_ops ops = {
	.read_version = version, .get_ic_info = info, .read_flash = pid_read,
	.send_cmd = command, .irq_enable = brl_irq_enbale, .reset = reset,
	.resume = resume, .suspend = brl_suspend, .esd_check = check,
	.after_event_handler = ack, .read = frame_read,
};
static void init_fixture(enum fault fault)
{
	memset(&host, 0, sizeof(host));
	host.irq.depth = 1;
	host.fault = fault;
	bus = (struct bus){ IC_TYPE_BERLIN_D, GOODIX_BUS_TYPE_SPI, 1 };
	device = (struct goodix_ts_core){
		.hw_ops = &ops, .bus = &bus, .irq = 42, .enable_touch_raw = 1,
		.board_data = { "goodix_firmware_annibale", "goodix_cfg_group_annibale",
			"annibale_gtp_thp_config.ini", 115600, 251000, 100 },
	};
	goodix_core_data = &device;
	recovery_coords = true;
}
static void test_probe(void)
{
	const enum fault fail[] = { LOCKDOWN, VERSION, INFO, FLASH, BAD_PID, NO_ROM,
		NO_PATCH, RAW, COORD, STAGE2, PANEL };
	for (size_t i = 0; i < sizeof(fail) / sizeof(*fail); i++) {
		init_fixture(fail[i]);
		assert(goodix_recovery_start(&device) < 0);
		assert(!device.irq_enabled && !device.input_dev && !host.notifier && !host.registered);
		if (fail[i] < RAW) assert(!host.commands);
		if (fail[i] == RAW || fail[i] == COORD) assert(device.enable_touch_raw);
		if (fail[i] == PANEL) assert(host.drained == 1);
	}
	init_fixture(OK);
	device.board_data.cfg_bin = "other";
	assert(goodix_recovery_start(&device) == -ENODEV && !host.commands);
	init_fixture(OK);
	bus.ic_type = 0;
	assert(goodix_recovery_start(&device) == -ENODEV && !host.commands);
}
static void build_frame(int n)
{
	memset(host.frame, 0, sizeof(host.frame));
	host.frame[0] = GOODIX_TOUCH_EVENT;
	host.frame[2] = n;
	goodix_append_checksum(host.frame, 6, CHECKSUM_MODE_U8_LE);
	if (n > GOODIX_MAX_TOUCH) return;
	for (int i = 0; i < n; i++) {
		u8 *point = &host.frame[8 + 8 * i];
		point[0] = i << 4;
		point[2] = 0x84; point[3] = 0x04; /* 1156 */
		point[4] = 0xce; point[5] = 0x09; /* 2510 */
	}
	goodix_append_checksum(host.frame + 8, n * 8, CHECKSUM_MODE_U8_LE);
}
static void report(int n)
{
	struct goodix_ts_event event = {};
	build_frame(n);
	assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_TOUCH);
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(host.input.fingers == (1 << n) - 1 && host.input.tool == !!n && host.input.touch == !!n);
	if (n) assert(host.input.x == 115600 && host.input.y == 251000);
}
static void test_input_resume(void)
{
	struct goodix_ts_event event = {};
	char value[8];
	init_fixture(OK);
	assert(!goodix_recovery_start(&device));
	assert(host.notifier && device.irq_enabled && core_module_prob_sate == CORE_MODULE_PROB_SUCCESS);
	assert(show_enable_touch_raw(value) == 2 && !strcmp(value, "0\n"));
	assert(store_enable_touch_raw("1", 1) == -EOPNOTSUPP && host.commands == 2);
	report(1);
	report(10);
	report(0);
	build_frame(11);
	assert(brl_event_handler(&device, &event) == -EINVAL);
	build_frame(3);
	host.frame[10]++;
	assert(brl_event_handler(&device, &event) == -EINVAL);
	host.fault = READ;
	assert(brl_event_handler(&device, &event) == -EIO);
	assert(!host.raw_reads && host.ack == 6);
	host.fault = OK;
	report(2);
	assert(!goodix_recovery_display(false, 0));
	assert(!device.irq_enabled && !host.input.touch && !host.input.tool && !host.input.fingers);
	assert(device.suspended && !device.ts_esd.esd_on && host.drained == 1);
	assert(!goodix_recovery_display(false, 0) && host.drained == 1);
	host.fault = RESUME;
	assert(!goodix_recovery_display(true, 0) && host.cycles == 1 && device.irq_enabled);
	report(1);
	host.fault = SLEEP;
	assert(goodix_recovery_display(false, 0) == -EIO);
	host.fault = SENSOR;
	assert(goodix_recovery_display(true, 0) == -ENODEV);
	assert(device.suspended && !device.irq_enabled && !device.ts_esd.esd_on);
	host.fault = COORD;
	assert(goodix_recovery_display(true, 0) == -EIO && !device.irq_enabled);
	host.fault = OK;
	assert(!goodix_recovery_display(true, 0) && !device.suspended && device.ts_esd.esd_on);
	assert(host.pid_reads == 1);
	event.request_code = REQUEST_TYPE_CONFIG;
	assert(goodix_ts_request_handle(&device, &event) == -EOPNOTSUPP && !host.config);
	event.request_code = REQUEST_TYPE_RESET;
	host.in_irq = true;
	assert(!goodix_ts_request_handle(&device, &event));
	host.fault = RESET;
	assert(goodix_ts_request_handle(&device, &event) == -EIO && !device.irq_enabled);
	host.in_irq = false;
	host.fault = OK;
	goodix_ts_esd_work(&device.ts_esd.esd_work.work);
	assert(device.irq_enabled && device.ts_esd.esd_work.work.pending == 1);
	host.fault = ESD;
	goodix_ts_esd_work(&device.ts_esd.esd_work.work);
	assert(device.irq_enabled && host.cycles == 5);
	goodix_recovery_stop(&device);
	assert(!device.irq_enabled && !host.registered && !host.notifier && !device.input_dev);
	assert(!goodix_core_data && goodix_recovery_display(true, 0) == -ENODEV);
}
static void test_normal_raw(void)
{
	char value[8];
	init_fixture(OK);
	recovery_coords = false;
	assert(store_enable_touch_raw("0", 1) == -EAGAIN);
	assert(show_enable_touch_raw(value) == -EAGAIN);
	host.registered = true;
	panel.hardware_operation.enable_touch_raw = goodix_htc_enable;
	assert(store_enable_touch_raw("foo", 3) == -EINVAL);
	assert(store_enable_touch_raw("2", 1) == -EINVAL);
	host.fault = COORD;
	assert(store_enable_touch_raw("0", 1) == -EIO);
	assert(device.enable_touch_raw && show_enable_touch_raw(value) == 2 && !strcmp(value, "1\n"));
	host.fault = OK;
	assert(store_enable_touch_raw("0", 1) == 1 && !device.enable_touch_raw);
	assert(store_enable_touch_raw("1", 1) == 1 && device.enable_touch_raw);
	struct goodix_ts_event event = { .request_code = REQUEST_TYPE_CONFIG };
	assert(!goodix_ts_request_handle(&device, &event) && host.config == 1);
	assert(brl_event_handler(&device, &event) == -EINVAL && host.raw_reads == 1);
}
static void test_power_rollback(void)
{
	struct regulator vdd = {}, avdd = {};

	init_fixture(OK);
	device.board_data.reset_gpio = 1;
	device.iovdd = &vdd;
	device.avdd = &avdd;
	vdd.fail_on = -ENODEV;
	assert(brl_power_on(&device, true) == -ENODEV && !vdd.active && !avdd.active);
	vdd.fail_on = 0;
	vdd.fail_off = -EIO;
	avdd.fail_on = -EAGAIN;
	assert(brl_power_on(&device, true) == -EAGAIN && !vdd.active && !avdd.active);
	avdd.fail_on = 0;
	host.fault = RESET;
	assert(brl_power_on(&device, true) == -ETIMEDOUT && !vdd.active && !avdd.active);
	assert(!gpio_high[1]);
	host.fault = OK;
	vdd.fail_off = 0;
	delay_ms = 0;
	assert(!brl_power_on(&device, true) && delay_ms == 130 && gpio_high[1]);
	avdd.fail_off = -EBUSY;
	assert(brl_power_on(&device, false) == -EBUSY && !vdd.active && !avdd.active);
	assert(delay_ms == 146 && !gpio_high[1]);

	device.board_data.iovdd_gpio = 2;
	device.board_data.avdd_gpio = 3;
	for (gpio_error = 1; gpio_error <= 3; gpio_error++) {
		assert(brl_power_on(&device, true) == -EINVAL);
		assert(!gpio_high[1] && !gpio_high[2] && !gpio_high[3]);
	}
}
int main(void)
{
	test_probe();
	test_input_resume();
	test_normal_raw();
	test_power_rollback();
	return 0;
}
