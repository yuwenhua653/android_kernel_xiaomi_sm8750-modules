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
#define GOODIX_MAX_STR_LABLE_LEN 40
#define GOODIX_PEN_MAX_PRESSURE 4096
#define GAME_ARRAY_LEN 4
#define GAME_ARRAY_SIZE 3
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
static void ts_info(const char *fmt, ...) {}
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
struct input_dev { int mutex, slot, x, y, fingers, touch, tool, syncs, info, width; };
struct goodix_ts_core;
struct goodix_ts_esd {
	bool irq_status;
	int esd_on;
	struct { int notifier_call; } esd_notifier;
	struct delayed_work esd_work;
	struct goodix_ts_core *ts_core;
};
struct goodix_ic_info_misc { u32 touch_data_addr, frame_data_addr, esd_addr; };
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
struct device { int id; };
static struct device spi;
struct bus { int ic_type, bus_type; struct device *dev; };
struct goodix_ts_core {
	int init_stage, enable_touch_raw, sync_mode, pm_resume_completion;
	int irq, irq_enabled, suspended, core_mutex, eventsdata, fod_finger;
	int fod_down_before_suspend, fingerprint_authstate, super_wallpaper, palm_status;
	unsigned long touch_id;
	struct goodix_ts_board_data board_data;
	struct regulator *avdd, *iovdd;
	int *pinctrl, *pin_sta_active, *pin_sta_suspend;
	int power_on;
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
	bool no_esd, late_restore, reset_on_enable;
	int reset_fault, low, high;
	int commands, cycles, restored, masks, drained, config, ack, pid_reads, raw_reads;
	int fod_mode, fod_updates, fod_pressed, overlay_reads;
	u8 frame[8 + 8 * GOODIX_MAX_TOUCH + 2 + 8];
} host;
#define irq_to_desc(index) (&host.irq)
static void disable_irq_nosync(int irq) { assert(host.irq.depth++ == 0); host.masks++; }
static void startup_reset_irq(void);
static void enable_irq(int irq)
{
	assert(host.registered && goodix_core_data->input_dev && !goodix_core_data->enable_touch_raw);
	assert(goodix_core_data->init_stage == CORE_INIT_STAGE2 && host.restored);
	assert(--host.irq.depth == 0);
	if (host.reset_on_enable)
		startup_reset_irq();
}
static void synchronize_irq(int irq)
{
	assert(!host.in_irq && host.irq.depth);
	host.drained++;
	/* An in-flight reset request observed esd_on before cancellation. */
	if (host.late_restore) {
		goodix_core_data->ts_esd.esd_work.work.pending = 1;
		host.late_restore = false;
	}
}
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
	ic->misc.esd_addr = host.no_esd ? 0 : 0x2000;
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
static int check(struct goodix_ts_core *cd)
{
	assert(cd->ic_info.misc.esd_addr);
	return host.fault == ESD ? -EIO : 0;
}
static int ack(struct goodix_ts_core *cd) { host.ack++; return 0; }
static int frame_read(struct goodix_ts_core *cd, u32 addr, u8 *out, u32 count)
{
	u32 offset = addr - cd->ic_info.misc.touch_data_addr;
	assert(offset + count <= sizeof(host.frame));
	if (offset && (host.frame[2] & 15) == 2) {
		assert(offset == 26 && count == 1 && !recovery_coords);
		assert(host.frame[0] == 0x88);
		host.overlay_reads++;
	}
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
	if (code == ABS_MT_WIDTH_MAJOR) dev->width = value;
}
static void input_report_key(struct input_dev *dev, int code, int value)
{
	if (code == BTN_TOUCH) dev->touch = value;
	if (code == BTN_TOOL_FINGER) dev->tool = value;
	if (code == BTN_INFO) dev->info = value;
}
static void input_sync(struct input_dev *dev) { dev->syncs++; }
#define input_mt_sync_frame(dev) ((void)0)
#define driver_get_touch_mode(id, mode) host.fod_mode
static void update_fod_press_status(int pressed)
{
	assert(!recovery_coords && host.fod_mode);
	host.fod_updates++;
	host.fod_pressed = pressed;
}
#define update_palm_sensor_value(...) assert(0)
#define goodix_parse_pen(pen, ...) ((void)(pen), assert(0))
struct tp_frame { u8 thp_frame[8]; u64 time_ns, frame_cnt; int fod_pressed; };
struct timespec64 { long tv_sec; };
struct rtc_time { int dummy; };
static struct tp_frame *raw_target;
static int raw_updates;
#define get_raw_data_base(id) (host.raw_reads++, raw_target)
#define ktime_get_real_ts64(ts) ((ts)->tv_sec = 0)
#define timespec64_to_ns(ts) ((ts)->tv_sec)
#define rtc_time64_to_tm(t, tm) ((void)(tm))
#define notify_raw_data_update(...) (assert(raw_target), raw_updates++)
#define goodix_send_ic_config(cd, type) (host.config++, 0)
static int goodix_ts_power_on(struct goodix_ts_core *cd) { host.cycles++; return 0; }
static int goodix_ts_power_off(struct goodix_ts_core *cd) { assert(host.irq.depth); return 0; }
#define INIT_DELAYED_WORK(dwork, fn) ((dwork)->work.pending = 0)
#define goodix_esd_notifier_callback 1
#define goodix_ts_register_notifier(ptr) assert((ptr)->notifier_call)
#define goodix_ts_unregister_notifier(ptr) ((void)(ptr))
static bool schedule_delayed_work(struct delayed_work *dwork, unsigned long ticks)
{
	assert(ticks == 3 * HZ);
	if (dwork->work.pending) return false;
	dwork->work.pending = 1;
	return true;
}
static bool cancel_delayed_work_sync(struct delayed_work *dwork)
{
	bool was_pending = dwork->work.pending;
	assert(!host.in_irq);
	dwork->work.pending = 0;
	return was_pending;
}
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
static int register_touch_panel(struct device *dev, int id, struct hardware_param *param, struct hardware_operation *ops)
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
#define gpio_get_value(pin) (gpio_high[(pin)])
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
	if (pin == 161) {
		if (level) host.high++;
		else host.low++;
		if (host.reset_fault == level + 1) return level ? -EBUSY : -EIO;
		return 0;
	}
	if (pin == gpio_error && level) return -EINVAL;
	gpio_high[pin] = level;
	return 0;
}
#define usleep_range(min, max) (delay_ms += (min) / 1000)
#define msleep(t) (delay_ms += (t))
#define brl_reset_after(cd) (host.fault == RESET ? -ETIMEDOUT : 0)
static int brl_select_spi_mode(struct goodix_ts_core *cd)
{
	assert(cd->bus->ic_type == IC_TYPE_BERLIN_D);
	return 0;
}

/* Annibale uses GPIO 161/162 and regulators for both supply rails. */
#define EPROBE_DEFER 517
#define PTR_ERR(p) ((long)(intptr_t)(p))
#define IS_ERR_OR_NULL(p) (!(p) || (uintptr_t)(p) >= (uintptr_t)-4095)
#define PINCTRL_STATE_ACTIVE "pmx_ts_active"
#define PINCTRL_STATE_SUSPEND "pmx_ts_suspend"
static int deferred, pin_handle, active_state, suspend_state, puts_count;
static int supplies_put;
static void devm_regulator_put(struct regulator *rail)
{
	assert(rail && !rail->active);
	supplies_put++;
}
static int *devm_pinctrl_get(struct device *dev)
{
	assert(dev == &spi);
	return deferred == 1 ? (void *)(intptr_t)-EPROBE_DEFER : &pin_handle;
}
static int *pinctrl_lookup_state(int *handle, const char *name)
{
	bool active = !strcmp(name, PINCTRL_STATE_ACTIVE);
	assert(handle == &pin_handle);
	if (deferred == (active ? 2 : 3)) return (void *)(intptr_t)-EPROBE_DEFER;
	return active ? &active_state : &suspend_state;
}
static void devm_pinctrl_put(int *handle)
{
	assert(handle == &pin_handle);
	puts_count++;
}
struct device_node { const char *gpio, *zero_property; int error; };
static int of_get_named_gpio(struct device_node *node, const char *key, int index)
{
	assert(!index);
	if (node->gpio && !strcmp(key, node->gpio)) return node->error;
	if (!strcmp(key, "goodix,reset-gpio")) return 161;
	if (!strcmp(key, "goodix,irq-gpio")) return 162;
	return -ENOENT;
}
static int of_property_read_string(struct device_node *node, const char *key, const char **v)
{
	if (!strcmp(key, "goodix,avdd-name")) *v = "avdd";
	else if (!strcmp(key, "goodix,iovdd-name")) *v = "vdd";
	else if (!strcmp(key, "goodix,firmware-name")) *v = "goodix_firmware_annibale";
	else if (!strcmp(key, "goodix,config-name")) *v = "goodix_cfg_group_annibale";
	else if (!strcmp(key, "goodix,thp-config-name")) *v = "annibale_gtp_thp_config.ini";
	else return -ENOENT;
	return 0;
}
static int of_property_read_u32(struct device_node *node, const char *key, u32 *v)
{
	if (node->zero_property && !strcmp(key, node->zero_property)) {
		*v = 0;
		return 0;
	}
	if (!strcmp(key, "goodix,irq-flags")) *v = 2;
	else if (!strcmp(key, "goodix,panel-max-x")) *v = 115600;
	else if (!strcmp(key, "goodix,panel-max-y")) *v = 251000;
	else if (!strcmp(key, "goodix,support-super-resolution")) *v = 100;
	else if (!strcmp(key, "goodix,panel-max-w")) *v = 255;
	else if (!strcmp(key, "goodix,panel-max-p")) *v = 4096;
	else return -ENOENT;
	return 0;
}
#define of_property_count_u32_elems(node, key) 12
#define of_property_read_u32_array(node, key, data, len) ((void)(data))
#define of_property_read_bool(node, key) false
static int strscpy(char *to, const char *from, size_t size)
{
	if (strlen(from) >= size) return -E2BIG;
	memcpy(to, from, strlen(from) + 1);
	return strlen(from);
}
#define board_data(cd) (&(cd)->board_data)
#define IRQF_ONESHOT 0x2000
#define IRQF_NO_AUTOEN 0x80000
static int irq_number, requested_flags, request_error;
#define gpio_to_irq(pin) (assert((pin) == 162), irq_number)
#define devm_request_threaded_irq(dev, irq, fn, thread, flags, name, cd) \
	(assert((irq) == 42), requested_flags = (flags), request_error)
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
	struct device_node node = {};

	memset(&host, 0, sizeof(host));
	host.irq.depth = 1;
	host.fault = fault;
	bus = (struct bus){ IC_TYPE_BERLIN_D, GOODIX_BUS_TYPE_SPI, &spi };
	device = (struct goodix_ts_core){
		.hw_ops = &ops, .bus = &bus, .irq = 42, .enable_touch_raw = 1,
	};
	assert(!goodix_parse_dt(&node, &device.board_data));
	goodix_core_data = &device;
	recovery_coords = true;
}
static void test_gpio_defer(void)
{
	const char *gpios[] = { "goodix,avdd-gpio", "goodix,iovdd-gpio",
				"goodix,reset-gpio", "goodix,irq-gpio" };
	struct goodix_ts_board_data data = {};
	struct device_node node = {};

	for (int i = 0; i < 4; ++i) {
		node.gpio = gpios[i];
		node.error = -EPROBE_DEFER;
		assert(goodix_parse_dt(&node, &data) == -EPROBE_DEFER);
		node.error = -ENOENT;
		assert(goodix_parse_dt(&node, &data) == (i < 2 ? 0 : -ENOENT));
	}
	init_fixture(OK);
	assert(device.board_data.reset_gpio == 161 && device.board_data.irq_gpio == 162);
	assert(!device.board_data.avdd_gpio && !device.board_data.iovdd_gpio);
	assert(!strcmp(device.board_data.avdd_name, "avdd") && !strcmp(device.board_data.iovdd_name, "vdd"));
	irq_number = -EPROBE_DEFER;
	assert(goodix_ts_map_irq(&device) == -EPROBE_DEFER && !requested_flags);
	irq_number = 42;
	assert(!goodix_ts_map_irq(&device) && device.irq == 42);
	request_error = -EPROBE_DEFER;
	assert(goodix_ts_irq_setup(&device) == -EPROBE_DEFER && !device.irq_enabled);
	request_error = 0;
	assert(!goodix_ts_irq_setup(&device) && !device.irq_enabled);
	assert(requested_flags == (2 | IRQF_ONESHOT | IRQF_NO_AUTOEN));
	recovery_coords = false;
	assert(!goodix_ts_irq_setup(&device) && device.irq_enabled);
	assert(requested_flags == (2 | IRQF_ONESHOT));
	for (deferred = 1; deferred <= 3; ++deferred) {
		puts_count = 0;
		assert(goodix_ts_pinctrl_init(&device) == -EPROBE_DEFER);
		assert(!device.pinctrl && puts_count == (deferred != 1));
	}
	deferred = 0;
	assert(!goodix_ts_pinctrl_init(&device));
	assert(device.pinctrl == &pin_handle && device.pin_sta_active == &active_state);
	assert(device.pin_sta_suspend == &suspend_state);
	struct regulator vdd = {}, avdd = {};
	device.iovdd = &vdd;
	device.avdd = &avdd;
	device.power_on = 1;
	goodix_ts_put_failed_supplies(&device);
	assert(!supplies_put && device.iovdd && device.avdd);
	device.power_on = 0;
	goodix_ts_put_failed_supplies(&device);
	goodix_ts_put_failed_supplies(&device);
	assert(supplies_put == 2 && !device.avdd && !device.iovdd);
	device.avdd = &avdd;
	goodix_ts_put_failed_supplies(&device);
	assert(supplies_put == 3 && !device.avdd);
	const char *invalid[] = {"goodix,panel-max-x", "goodix,panel-max-y", "goodix,support-super-resolution"};
	for (int i = 0; i < 3; ++i) {
		node.zero_property = invalid[i];
		assert(goodix_parse_dt_resolution(&node, &data) == -EINVAL);
	}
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
	strcpy(device.board_data.cfg_bin, "other");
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

/* As in goodix_ts_threadirq_func, every interrupt shares the same event. */
static void send_header(struct goodix_ts_event *event, u8 status, u8 code)
{
	int ack_before = host.ack;

	memset(host.frame, 0, sizeof(host.frame));
	host.frame[0] = status;
	host.frame[2] = code;
	goodix_append_checksum(host.frame, 6, CHECKSUM_MODE_U8_LE);
	assert(!brl_event_handler(&device, event));
	assert(host.ack == ack_before + 1);
}

static void test_event_reuse(bool recovery)
{
	struct goodix_ts_event event = {};

	init_fixture(OK);
	if (recovery) {
		assert(!goodix_recovery_start(&device));
	} else {
		recovery_coords = false;
		device.enable_touch_raw = 0;
	}
	build_frame(1);
	assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_TOUCH);
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(host.input.x == 115600 && host.input.y == 251000);
	/* Re-reporting must not apply the display scale a second time. */
	assert(event.touch_data.coords[0].x == 1156 && event.touch_data.coords[0].y == 2510);
	send_header(&event, 0x08, 0);
	assert(event.event_type == EVENT_INVALID && !event.touch_data.touch_num);
	assert(!event.touch_data.coords[0].x && !event.touch_data.coords[0].y);
	assert(host.input.syncs == 1 && host.input.touch && host.input.fingers == 1);

	/* Reject a second contact with an impossible or repeated slot. */
	for (int id = 0; id <= 15; id += 15) {
		int ack_before = host.ack;

		build_frame(2);
		host.frame[16] = id << 4;
		goodix_append_checksum(host.frame + 8, 16, CHECKSUM_MODE_U8_LE);
		assert(brl_event_handler(&device, &event) == -EINVAL);
		assert(event.event_type == EVENT_INVALID && !event.touch_data.coords[0].status);
		assert(host.ack == ack_before + 1 && host.input.fingers == 1 && host.input.touch);
	}
	/* The limit is inclusive. Drop an entire checksummed frame if the
	 * second finger exceeds either input axis after scaling.
	 */
	for (int axis = 2; axis <= 4; axis += 2) {
		build_frame(2);
		host.frame[16 + axis]++;
		goodix_append_checksum(host.frame + 8, 16, CHECKSUM_MODE_U8_LE);
		assert(brl_event_handler(&device, &event) == -EINVAL);
		assert(event.event_type == EVENT_INVALID && !event.touch_data.coords[0].status);
		assert(host.input.syncs == 1 && host.input.fingers == 1);
	}
	build_frame(0);
	assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_TOUCH);
	assert(event.touch_data.coords[0].status == TS_RELEASE);
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(!host.input.touch && !host.input.fingers);

	send_header(&event, GOODIX_REQUEST_EVENT, BRL_REQUEST_CODE_RESET);
	assert(event.event_type == EVENT_REQUEST && event.request_code == REQUEST_TYPE_RESET);
	send_header(&event, GOODIX_REQUEST_EVENT, BRL_REQUEST_CODE_REF_ERR);
	assert(event.event_type == EVENT_INVALID && !event.request_code);
	send_header(&event, GOODIX_REQUEST_EVENT, BRL_REQUEST_CODE_CONFIG);
	assert(event.event_type == EVENT_REQUEST && event.request_code == REQUEST_TYPE_CONFIG);
	send_header(&event, GOODIX_REQUEST_EVENT, BRL_REQUEST_CODE_CLOCK);
	assert(event.event_type == EVENT_INVALID && !event.request_code);
	send_header(&event, GOODIX_GESTURE_EVENT, 0);
	assert(event.event_type == EVENT_GESTURE);
	host.frame[6]++;
	assert(brl_event_handler(&device, &event) == -EINVAL && event.retry);
	assert(event.event_type == EVENT_INVALID);
	build_frame(1);
	assert(!brl_event_handler(&device, &event) && !event.retry);
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(host.input.touch && host.input.fingers == 1);
	report(0);
	if (recovery)
		goodix_recovery_stop(&device);
}

static void test_coordinate_limits(bool recovery)
{
	struct goodix_ts_event event = {};
	int syncs;

	init_fixture(OK);
	if (recovery) {
		assert(!goodix_recovery_start(&device));
	} else {
		recovery_coords = false;
		device.enable_touch_raw = 0;
	}
	host.fod_mode = 1;
	/* A real FOD packet at the inclusive upper limits. */
	build_frame(1);
	host.frame[0] = GOODIX_POWERON_FOD_EVENT;
	host.frame[9] = 1;
	host.frame[18] = 70;
	goodix_append_checksum(host.frame, 6, CHECKSUM_MODE_U8_LE);
	goodix_append_checksum(host.frame + 8, 8, CHECKSUM_MODE_U8_LE);
	assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_TOUCH);
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(host.input.x == 115600 && host.input.y == 251000);
	assert(host.input.touch && host.input.fingers == 1 && device.touch_id == 1);
	assert(host.input.width == (recovery ? 0 : 70));
	assert(host.input.info == !recovery && host.fod_pressed == !recovery);
	syncs = host.input.syncs;

	/* Valid checksum, but the second point exceeds X or Y by one raw unit.
	 * Neither the contact map nor FOD-up may take effect for this packet.
	 */
	for (int axis = 0; axis < 2; ++axis) {
		int ack_before = host.ack;

		build_frame(2);
		host.frame[8] = 2 << 4;
		host.frame[18 + 2 * axis]++;
		goodix_append_checksum(host.frame + 8, 16, CHECKSUM_MODE_U8_LE);
		assert(brl_event_handler(&device, &event) == -EINVAL);
		assert(host.ack == ack_before + 1 && event.event_type == EVENT_INVALID);
		assert(!event.touch_data.touch_num && !event.touch_data.coords[2].status);
		assert(device.eventsdata == GOODIX_POWERON_FOD_EVENT);
		assert(host.input.syncs == syncs && host.input.fingers == 1 && device.touch_id == 1);
		assert(host.input.info == !recovery && host.fod_updates == !recovery);
	}
	build_frame(0);
	assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_TOUCH);
	assert(event.touch_data.coords[0].status == TS_RELEASE);
	assert(!event.touch_data.coords[1].status && !event.touch_data.coords[2].status);
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(!host.input.touch && !host.input.info && !host.input.width);
	assert(!host.fod_pressed && host.fod_updates == (recovery ? 0 : 2));

	/* Panel settings, including the scale factor, determine the limits. */
	device.board_data.super_resolution_factor = 50;
	device.board_data.panel_max_x = 57800;
	device.board_data.panel_max_y = 125500;
	build_frame(1);
	assert(!brl_event_handler(&device, &event));
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(host.input.x == 57800 && host.input.y == 125500);
	device.board_data.panel_max_x--;
	assert(brl_event_handler(&device, &event) == -EINVAL);
	memset(host.frame + 10, 0, 4);
	goodix_append_checksum(host.frame + 8, 8, CHECKSUM_MODE_U8_LE);
	assert(!brl_event_handler(&device, &event));
	goodix_ts_report_finger(&host.input, &event.touch_data);
	assert(host.input.touch && !host.input.x && !host.input.y);
	report(0);
	if (recovery)
		goodix_recovery_stop(&device);
}

static void test_two_finger_overlay(bool recovery)
{
	struct goodix_ts_event event = {};

	init_fixture(OK);
	if (recovery) {
		assert(!goodix_recovery_start(&device));
	} else {
		recovery_coords = false;
		device.enable_touch_raw = 0;
	}
	host.fod_mode = 1;
	/* Byte 26 was the third finger's X low byte (132), then an overlay. */
	report(3);
	for (int i = 0; i < 3; i++) {
		int before = host.ack;
		int value = i == 1 || recovery ? 0 : 70 + i;

		build_frame(2);
		host.frame[0] = GOODIX_POWERON_FOD_EVENT;
		host.frame[26] = 70 + i;
		goodix_append_checksum(host.frame, 6, CHECKSUM_MODE_U8_LE);
		host.fault = i == 1 ? READ : OK;
		assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_TOUCH);
		assert(host.ack == before + 1);
		goodix_ts_report_finger(&host.input, &event.touch_data);
		assert(host.input.fingers == 3 && host.input.touch);
		assert(host.input.width == value && host.input.info == !recovery);
		assert(host.overlay_reads == (recovery ? 0 : i + 1));
	}
	report(2);
	assert(!host.input.width && !host.input.info && !host.fod_pressed);
	report(0);
	if (recovery)
		goodix_recovery_stop(&device);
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
	device.ts_esd.irq_status = true;
	assert(goodix_ts_request_handle(&device, &event) == -EIO && !device.irq_enabled);
	host.in_irq = false;
	host.fault = OK;
	assert(device.ts_esd.esd_work.work.pending == 1);
	device.ts_esd.esd_work.work.pending = 0;
	goodix_ts_esd_work(&device.ts_esd.esd_work.work);
	assert(device.irq_enabled && device.ts_esd.esd_work.work.pending == 1);
	host.fault = ESD;
	device.ts_esd.esd_work.work.pending = 0;
	goodix_ts_esd_work(&device.ts_esd.esd_work.work);
	assert(device.irq_enabled && host.cycles == 5);
	goodix_recovery_stop(&device);
	assert(!device.irq_enabled && !host.registered && !host.notifier && !device.input_dev);
	assert(!goodix_core_data && goodix_recovery_display(true, 0) == -ENODEV);
}

static void startup_reset_irq(void)
{
	struct goodix_ts_event reset_event = { .request_code = REQUEST_TYPE_RESET };

	host.reset_on_enable = false;
	assert(!device.ts_esd.ts_core && !device.ts_esd.esd_on);
	host.in_irq = true;
	assert(goodix_ts_request_handle(&device, &reset_event) == -EIO);
	host.in_irq = false;
	assert(!device.irq_enabled && !device.ts_esd.esd_work.work.pending);
}

static void test_reset_edges_and_deferred_restore(void)
{
	struct goodix_ts_event reset_event = { .request_code = REQUEST_TYPE_RESET };
	struct work_struct *work = &device.ts_esd.esd_work.work;

	ops.reset = brl_reset;
	ops.resume = brl_resume;
	for (int error = 0; error <= 2; ++error) {
		init_fixture(OK);
		host.no_esd = true;
		assert(!goodix_recovery_start(&device));
		assert(!work->pending);
		host.reset_fault = error;
		host.in_irq = true;
		device.ts_esd.irq_status = true;
		int ret = goodix_ts_request_handle(&device, &reset_event);
		host.in_irq = false;
		assert(ret == (error == 1 ? -EIO : error == 2 ? -EBUSY : 0));
		assert(host.low == 1 && host.high == (error != 1));
		assert(host.commands == (error ? 2 : 4));
		assert(device.irq_enabled == !error && !host.drained);
		assert(work->pending == !!error);
		if (error) {
			work->pending = 0;
			goodix_ts_esd_work(work);
			assert(device.irq_enabled && host.cycles == 1 && !work->pending);
		}
		assert(!goodix_recovery_display(false, 0));
		assert(!goodix_recovery_display(true, 0));
		assert(host.cycles == (error ? 2 : 0) && device.irq_enabled && !work->pending);
		goodix_recovery_stop(&device);
	}

	/* The first IRQ can fail before the delayed work is initialized. */
	init_fixture(OK);
	ops.esd_check = NULL;
	host.reset_on_enable = true;
	host.reset_fault = 1;
	assert(!goodix_recovery_start(&device));
	assert(!host.reset_on_enable && !device.irq_enabled && work->pending);
	host.reset_fault = 0;
	work->pending = 0;
	goodix_ts_esd_work(work);
	assert(device.irq_enabled && host.cycles == 1 && !work->pending);
	goodix_recovery_stop(&device);
	ops.esd_check = check;

	/* No periodic check is possible. A failed one-shot must not loop. */
	init_fixture(OK);
	host.no_esd = true;
	assert(!goodix_recovery_start(&device));
	host.fault = COORD;
	host.in_irq = true;
	assert(goodix_ts_request_handle(&device, &reset_event) == -EIO);
	host.in_irq = false;
	assert(work->pending && !device.irq_enabled);
	work->pending = 0;
	goodix_ts_esd_work(work);
	assert(!work->pending && !device.irq_enabled && host.cycles == 1);
	host.fault = OK;
	host.late_restore = true;
	assert(!goodix_recovery_display(false, 0) && !work->pending);
	assert(!goodix_recovery_display(true, 0) && device.irq_enabled);
	host.reset_fault = 1;
	host.in_irq = true;
	assert(goodix_ts_request_handle(&device, &reset_event) == -EIO);
	host.in_irq = false;
	assert(work->pending);
	goodix_recovery_stop(&device);
	assert(!work->pending && !device.irq_enabled);
	ops.reset = reset;
	ops.resume = resume;
}
static void test_normal_raw(void)
{
	struct tp_frame raw = {};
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
	raw_target = &raw;
	device.sync_mode = SYNC;
	host.frame[0] = GOODIX_FRAME_EVENT;
	assert(!brl_event_handler(&device, &event) && event.event_type == EVENT_FRAME);
	assert(raw.thp_frame[0] == GOODIX_FRAME_EVENT && host.ack == 1 && raw_updates == 1);
	raw_target = NULL;
	device.sync_mode = DIFF_AUTO_SYNC;
	assert(store_enable_touch_raw("0", 1) == 1);
	send_header(&event, 0x08, 0);
	assert(event.event_type == EVENT_INVALID && !event.request_code && raw_updates == 1);
	report(1);
	device.fingerprint_authstate = 1;
	device.input_dev = &host.input;
	goodix_ts_release_connects(&device);
	assert(!device.touch_id && !host.input.fingers && !host.input.touch && !host.input.tool);
	report(1);
	report(0);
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
	test_gpio_defer();
	test_probe();
	test_event_reuse(true);
	test_event_reuse(false);
	test_coordinate_limits(true);
	test_coordinate_limits(false);
	test_two_finger_overlay(false);
	test_two_finger_overlay(true);
	test_input_resume();
	test_reset_edges_and_deferred_restore();
	test_normal_raw();
	test_power_rollback();
	return 0;
}
