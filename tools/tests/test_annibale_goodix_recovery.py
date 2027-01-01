# SPDX-License-Identifier: GPL-2.0-only
"""Build the Annibale Goodix paths with a fake SPI controller and input sink."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
TOUCH = HERE.parents[1] / 'xiaomi/touch/annibale'
DRIVER = TOUCH / 'goodix_9916k'
CORE = (DRIVER / 'goodix_ts_core.c').read_text()
HW = (DRIVER / 'goodix_brl_hw.c').read_text()
HEADER = (DRIVER / 'goodix_ts_core.h').read_text()
UTIL = (DRIVER / 'goodix_ts_utils.c').read_text()
SYS = (TOUCH / 'xiaomi/xiaomi_touch_sys.c').read_text()


def function(code, name):
    m = re.search(r'^(?:static )?(?:int|void|u32|bool) ' + name + r'\([^;]+?\n\{', code, re.M)
    if not m:
        raise AssertionError(name)
    return code[m.start():code.index('\n}', m.start()) + 2]


def declaration(code, name):
    m = re.search(r'^(?:struct|enum) ' + name + r'\s*\{', code, re.M)
    return code[m.start():code.index('\n};', m.start()) + 3]


class GoodixRecoveryTests(unittest.TestCase):
    def test_opt_in_probe_and_irq_order(self):
        self.assertIn('static bool recovery_coords;', CORE)
        self.assertIn('module_param(recovery_coords, bool, 0444);', CORE)
        probe = function(CORE, 'goodix_ts_probe')
        dt_error = probe[probe.index('ret = goodix_parse_dt('):probe.index('core_data->hw_ops =')]
        self.assertRegex(dt_error, r'if \(ret == -EPROBE_DEFER\)\s+goto err_out;')
        self.assertNotIn('ret = -EINVAL;', dt_error)
        pins = probe[probe.index('ret = goodix_ts_pinctrl_init('):probe.index('ret = goodix_ts_power_on(')]
        self.assertEqual(len(re.findall(r'if \(ret == -EPROBE_DEFER\)\s+goto err_out;', pins)), 2)
        self.assertLess(probe.index('goodix_ts_map_irq('), probe.index('goodix_ts_power_init('))
        self.assertIn('goodix_ts_put_failed_supplies(core_data);', probe[probe.index('err_out:'):])
        later = probe.index('ret = goodix_start_later_init(')
        for name in ('goodix_tools_init(', 'goodix_ts_register_notifier(', 'device_init_wakeup('):
            self.assertGreater(probe.index(name), later)
        self.assertRegex(probe[later:], r'goodix_modules.core_data = NULL;\s+'
                         r'goodix_ts_power_off\(core_data\);\s+goto err_out;')
        self.assertRegex(probe, r'(?s)goodix_parse_dt\(.*->dev_confirm\(core_data\);.*'
                         r'if \(recovery_coords\) \{\s+if \(!ret\)\s+ret = goodix_recovery_start'
                         r'.*?if \(!ret\)\s+return 0;.*?goto err_out;.*?goodix_start_later_init\(')
        self.assertRegex(function(CORE, 'goodix_ts_stage2_init'),
                         r'(?s)goodix_ts_irq_setup\(cd\).*if \(recovery_coords\)\s+return 0;'
                         r'.*goodix_ts_sysfs_init\(cd\).*schedule_work\(&cd->self_check_work\)')
        self.assertIn('recovery_coords ? IRQF_NO_AUTOEN : 0', function(CORE, 'goodix_ts_irq_setup'))
        self.assertIn('goodix_core_data->enable_touch_raw = 1;', function(CORE, 'goodix_start_later_init'))
        for name in ('start', 'coordinates', 'restore', 'display'):
            self.assertNotRegex(function(CORE, 'goodix_recovery_' + name),
                                'request_firmware|fw_update|send_ic_config|write_flash|self_check')

    def test_resident_firmware_input_and_resume(self):
        types = [declaration(HEADER, name) for name in (
            'goodix_fw_version', 'goodix_ts_cmd', 'ts_event_type', 'ts_request_type',
            'goodix_ts_coords', 'goodix_touch_data', 'goodix_ts_event',
            'goodix_core_init_stage', 'SYNC_MODE', 'goodix_ts_board_data')]
        constants = HW[HW.index('#define IRQ_EVENT_HEAD_LEN'):HW.index('static int goodix_parse_finger')]
        parts = [constants, declaration(HW, 'brl_request_code'), function(CORE, 'goodix_recovery_coords_enabled')]
        for code, names in (
            (UTIL, ('goodix_append_checksum', 'checksum_cmp')),
            (HW, ('brl_power_on', 'brl_irq_enbale', 'goodix_htc_enable_touch_raw', 'goodix_htc_enable_touch_coord',
                  'goodix_htc_enable', 'goodix_parse_finger', 'goodix_touch_handler',
                  'brl_event_handler', 'brl_suspend', 'brl_reset', 'brl_resume')),
            (CORE, ('goodix_parse_dt_resolution', 'goodix_parse_dt', 'goodix_ts_irq_setup', 'goodix_ts_pinctrl_init',
                    'goodix_ts_map_irq', 'goodix_ts_put_failed_supplies',
                    'goodix_ts_report_finger', 'goodix_ts_release_connects',
                    'goodix_recovery_coordinates', 'goodix_ts_request_handle',
                    'goodix_ts_esd_off', 'goodix_recovery_quiesce', 'goodix_recovery_park',
                    'goodix_recovery_restore', 'goodix_ts_esd_work', 'goodix_ts_esd_on', 'goodix_ts_esd_init',
                    'goodix_recovery_display', 'goodix_recovery_start', 'goodix_recovery_stop'))):
            parts.extend(function(code, name) for name in names)
        parts.append(SYS[SYS.index('CREATE_ATTR(enable_touch_raw,'):SYS.index('CREATE_ATTR(palm_sensor,')])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'types.inc').write_text('\n'.join(types) + '\n')
            (root / 'driver.inc').write_text('\n'.join(parts) + '\n')
            binary = root / 'goodix'
            flags = ['-std=gnu11', '-Wall', '-Werror', '-fsanitize=undefined',
                     '-fno-sanitize-recover=all']
            if os.environ.get('ANNIBALE_HOST_SANITIZE') == '1':
                flags.extend(['-fsanitize=address', '-fno-pie', '-no-pie'])
            subprocess.run(['cc', *flags, '-I', tmp, str(HERE / 'annibale_goodix_recovery.c'),
                            '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
