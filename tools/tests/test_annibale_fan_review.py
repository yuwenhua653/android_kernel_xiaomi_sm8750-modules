# SPDX-License-Identifier: GPL-2.0-only
"""Offline C fault-injection checks. The driver is never loaded."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


FILE = Path(__file__).resolve().parents[2] / 'xiaomi/accessory/annibale/mca_pwm_fan.c'


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}', start)] + '\n}\n'


SUPPORT = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
#include <limits.h>
struct pwm_state { u64 period, duty_cycle; bool enabled; };
struct device { void *of_node; };
struct platform_device { struct device dev; void *data; };
struct pwm_fan_ctx {
    struct pwm_state fan_pwm_state;
    void *pwm_dev, *ldo;
    int gpio_shifter_en, ldo_voltage_uv, lock, ldo_nb, overcurrent;
    u32 real_speed, pwm_duty;
    bool stopping, sysfs_live, notifier_live, fan_enabled;
    int fault_work, speed_dynamic_adjust_work, speed_detect_req_work, ldo_status_detect_work;
};

static int step, fail_at, votes, output, applied, drained, removed, detached;
static int fan_sysfs_attr_group;
#define div_u64(a,b) ((a)/(b))
#define mutex_lock(p) assert(++*(p) == 1)
#define mutex_unlock(p) assert(--*(p) == 0)
#define atomic_read(p) (*(p))
#define WRITE_ONCE(p,x) ((p)=(x))
#define mca_log_err(...) ((void)0)
#define msleep(t) ((void)0)
static int status(void) { return ++step == fail_at ? -EIO : 0; }
static int regulator_set_voltage(void *r, int a, int b) { return status(); }
static int regulator_enable(void *r)
{
    int ret = status();
    if (!ret) votes++;
    return ret;
}
static int regulator_disable(void *r)
{
    int ret = status();
    if (!ret) assert(--votes == 0);
    return ret;
}
static int pwm_apply_state(void *p, struct pwm_state *s)
{
    int ret = status();
    if (!ret) applied = s->enabled;
    return ret;
}
static void gpio_set_value_cansleep(int pin, int value) { output = value; }
static struct pwm_fan_ctx *platform_get_drvdata(struct platform_device *dev) { return dev->data; }
static void mca_sysfs_remove_link_group(const char *a, const char *b, void *dev, int *group)
{
    assert(!drained);
    removed++;
}
static void devm_regulator_unregister_notifier(void *r, int *nb)
{
    assert(!drained);
    detached++;
}
static void cancel_work_sync(int *work) { drained++; }
static void cancel_delayed_work_sync(int *work) { drained++; }
"""


TEST = r"""
int main(void)
{
    struct pwm_fan_ctx ctx;
    struct platform_device dev = { .data = &ctx };

    for (int i = 1; i <= 4; i++) {
        memset(&ctx, 0, sizeof(ctx));
        step = 0;
        fail_at = i;
        assert(fan_set_duty(&ctx, 1) == -EIO);
        assert(!votes && !output && !applied && !ctx.fan_enabled);
    }
    memset(&ctx, 0, sizeof(ctx));
    fail_at = step = 0;
    assert(fan_set_duty(&ctx, 101) == -EINVAL && !step);
    ctx.overcurrent = 1;
    assert(fan_set_duty(&ctx, 1) == -EBUSY && !step);
    ctx.overcurrent = 0;
    assert(!fan_set_duty(&ctx, 1) && votes == 1 && output && applied);
    ctx.sysfs_live = true;
    ctx.notifier_live = true;
    fan_stop(&dev);
    assert(!votes && !output && !applied && !ctx.fan_enabled);
    assert(ctx.stopping && !ctx.lock && removed == 1 && detached == 1 && drained == 4);
    fan_stop(&dev);
    assert(removed == 1 && detached == 1 && drained == 4);
    assert(fan_set_duty(&ctx, 1) == -EBUSY);

    /* Simulate sysfs publication failure after notifier registration. */
    memset(&ctx, 0, sizeof(ctx));
    ctx.notifier_live = true;
    removed = detached = drained = step = 0;
    fan_stop(&dev);
    assert(!removed && detached == 1 && drained == 4 && !step);
    return 0;
}
"""


class ReviewTests(unittest.TestCase):
    def test_faults_and_cleanup(self):
        text = FILE.read_text()
        parts = [function(text, start) for start in (
            'static int fan_apply(', 'static int fan_power_off(',
            'static int fan_set_duty(', 'static void fan_stop(')]
        with tempfile.TemporaryDirectory() as name:
            executable = Path(name) / 'fan-check'
            source = executable.with_suffix('.c')
            source.write_text('\n'.join([SUPPORT, *parts, TEST]))
            flags = ['-std=gnu11', '-O2', '-Wall', '-Werror']
            if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fno-pie', '-no-pie', '-fsanitize=address,undefined',
                          '-fno-sanitize-recover=all']
            subprocess.run(['gcc', *flags, source, '-o', executable], check=True)
            subprocess.run([executable], cwd=name, check=True)

    def test_binding_and_publication_order(self):
        text = FILE.read_text()
        probe = function(text, 'static int fan_probe(')
        self.assertIn('of_device_is_compatible(np, "xm,xm-pwm-fan")', probe)
        self.assertIn('.compatible = "xm,xm-pwm-fan"', text)
        self.assertIn('MODULE_ALIAS("platform:pwm-fan")', text)
        self.assertNotIn('regulator_disable(', probe)
        self.assertNotIn('regulator_enable(', probe)
        self.assertNotIn('pwm_apply_state(', probe)
        self.assertLess(probe.rindex('INIT_DELAYED_WORK'), probe.index('register_notifier('))
        self.assertLess(probe.index('register_notifier('), probe.index('mca_sysfs_create_link_group('))
        self.assertIn('fan_stop(pdev);', probe)


if __name__ == '__main__':
    unittest.main()
