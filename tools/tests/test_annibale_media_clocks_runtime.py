# SPDX-License-Identifier: GPL-2.0-only
"""Simulated USB shell responses only. Never start adb."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from posixpath import dirname, relpath
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_annibale_media_clocks_runtime as probe


RELEASE = '6.6.144-4k-g123456789abc'
VENDOR = ('getprop', 'ro.product.vendor.device')
PRODUCT = ('getprop', 'ro.product.device')
VERSION = ('uname', '-r')
LIST = ('grep', '-E', "'^(camcc_sun|cambistmclkcc_sun|evacc_sun|videocc_sun|dispcc_sun)[[:space:]]'",
        '/proc/modules')
NAMES = ('camcc_sun', 'cambistmclkcc_sun', 'evacc_sun', 'videocc_sun', 'dispcc_sun')
LIVE = '\n'.join(n + ' 100 0 - Live 0x123abc (OE)' for n in NAMES)
BUS = '/sys/bus/platform/'
CAM = BUS + 'devices/ade0000.clock-controller'
MX = BUS + 'devices/af00000.clock-controller:clock-controller@af02000'


def allowed():
    rows = {VENDOR: 'annibale', PRODUCT: 'generic', VERSION: RELEASE, LIST: LIVE}
    for module, driver, address, pm in (
            ('camcc_sun', 'cam_cc-sun', 'ade0000', 'suspended'),
            ('cambistmclkcc_sun', 'cam_bist_mclk_cc-sun', '1760000', 'suspended'),
            ('evacc_sun', 'eva_cc-sun', 'abf0000', 'active'),
            ('videocc_sun', 'video_cc-sun', 'aaf0000', 'active'),
            ('dispcc_sun', 'disp_cc-sun', 'af00000', 'active'),
            ('dispcc_sun', 'disp_cc_mx-sun', 'af02000', 'unsupported')):
        mod = '/sys/module/' + module
        drv = BUS + 'drivers/' + driver
        dev = BUS + 'devices/' + address + '.clock-controller'
        node = '/sys/firmware/devicetree/base/soc/clock-controller@' + address
        physical = '/sys/devices/platform/soc/'
        if address == 'af02000':
            dev = MX
            node = '/sys/firmware/devicetree/base/soc/clock-controller@af00000/clock-controller@af02000'
            physical += 'af00000.clock-controller/'
        physical += dev.split('/')[-1]
        rows['cat', mod + '/initstate'] = 'live'
        rows['readlink', mod + '/drivers/platform:' + driver] = relpath(drv, mod + '/drivers')
        rows['readlink', drv + '/module'] = relpath(mod, drv)
        rows['readlink', dev] = relpath(physical, dirname(dev))
        rows['readlink', drv + '/' + dev.split('/')[-1]] = relpath(physical, drv)
        rows['readlink', dev + '/driver'] = relpath(drv, physical)
        rows['readlink', dev + '/of_node'] = relpath(node, physical)
        rows['stat', '-c', '%f', dev + '/power'] = '41ed'
        rows['cat', dev + '/power/runtime_status'] = pm
    return rows


class ClockRuntimeTests(unittest.TestCase):
    def run_probe(self, changes=None, exit_code=2):
        rows = allowed()
        self.assertLessEqual(set(changes or {}), set(rows))
        rows.update(changes or {})
        calls = []

        def fake(args):
            self.assertEqual(args[:3], ['adb-sim', '-d', 'shell'])
            key = tuple(args[3:])
            self.assertIn(key, rows)
            calls.append(key)
            value = rows[key]
            if isinstance(value, list):
                value = value.pop(0)
            if value is None:
                return {'status': 'error', 'stdout': 'active', 'stderr': 'denied private-id'}
            if isinstance(value, dict):
                return value
            return {'status': 'ok', 'stdout': value, 'stderr': ''}

        out, err = StringIO(), StringIO()
        with patch.object(probe, 'execute', side_effect=fake), \
                patch.object(probe, 'expected_release', return_value=RELEASE), \
                patch.object(sys, 'argv', ['probe', '--adb', 'adb-sim']), \
                redirect_stdout(out), redirect_stderr(err):
            if exit_code:
                with self.assertRaises(SystemExit) as caught:
                    probe.main()
                self.assertEqual(caught.exception.code, exit_code)
            else:
                probe.main()
                self.assertEqual(set(calls), set(rows))
        for secret in (RELEASE, '0x123abc', 'private-id', 'generic', 'denied', '/sys/'):
            self.assertNotIn(secret, out.getvalue() + err.getvalue())
        if exit_code == 1:
            self.assertFalse(out.getvalue())
            return calls
        report = json.loads(out.getvalue())
        self.assertFalse(report['pm_behavior_tested'])
        self.assertFalse(report['hardware_verified'])
        self.assertEqual(report['metadata_complete'], exit_code == 0)
        self.assertEqual(set(report['clocks']), set(NAMES))
        return report

    def test_only_clock_metadata_and_display_mx_child(self):
        rows = self.run_probe(exit_code=0)['clocks']
        self.assertEqual({r['evidence'] for r in rows.values()}, {'bound'})
        self.assertEqual({r['runtime_status'] for r in rows.values()}, {'active', 'suspended'})
        self.assertEqual(rows['dispcc_sun']['mx']['runtime_status'], 'unsupported')
        self.assertEqual(rows['dispcc_sun']['mx']['evidence'], 'bound')
        self.run_probe({VENDOR: '', PRODUCT: 'annibale'}, 0)

    def test_wrong_unavailable_or_changed_target(self):
        for changes in ({VENDOR: 'other', PRODUCT: 'annibale'}, {VENDOR: None, PRODUCT: None},
                        {VENDOR: None, PRODUCT: 'annibale'}):
            self.assertEqual(set(self.run_probe(changes, 1)), {VENDOR, PRODUCT})
        self.run_probe({PRODUCT: ['generic', 'other']}, 1)
        self.run_probe({VENDOR: ['annibale', 'other']}, 1)

    def test_unreadable_metadata_is_unknown(self):
        rows = self.run_probe({key: None for key in allowed() if key[0] != 'getprop'})['clocks']
        for item in (*rows.values(), rows['dispcc_sun']['mx']):
            self.assertEqual(item['evidence'], 'unknown')
            self.assertEqual(item['runtime_status'], 'unknown')

    def test_release_change_or_mismatch(self):
        for raw, expected in ((None, 'unknown'), ('wrong-private-id', 'mismatch'),
                              ([RELEASE, 'other'], 'changed'), ([RELEASE, None], 'unknown')):
            self.assertEqual(self.run_probe({VERSION: raw})['kernel_release'], expected)

    def test_module_duplicate_partial_transition_or_wrong_name(self):
        for value in (None, LIVE.replace('Live', 'Loading'), LIVE.replace('Live', 'Unloading'),
                      LIVE.replace('camcc_sun ', 'camcc_sun_extra '), LIVE + '\n' + LIVE,
                      LIVE.replace('0x123abc', 'private-id')):
            self.run_probe({LIST: [LIVE, value]})
        for value in (None, 'coming', 'going', 'live\nprivate-id'):
            self.run_probe({('cat', '/sys/module/dispcc_sun/initstate'): value})

    def test_wrong_links_in_either_direction_or_wrong_of_node(self):
        for key in allowed():
            if key[0] == 'readlink':
                with self.subTest(key=key):
                    self.run_probe({key: '/sys/private-id/elsewhere'})
        result = self.run_probe({('readlink', MX + '/driver'): None})
        self.assertEqual(result['clocks']['dispcc_sun']['mx']['evidence'], 'registered')

    def test_pm_directory_wrong_type_or_unknown(self):
        for mode, expected in (('81a4', 'wrong_type'), ('41ed\nprivate-id', 'unknown'), (None, 'unknown')):
            row = self.run_probe({('stat', '-c', '%f', CAM + '/power'): mode})['clocks']['camcc_sun']
            self.assertEqual(row['power_directory'], expected)
            self.assertEqual(row['runtime_status'], 'unknown')

    def test_runtime_failure_transition_and_denied_status(self):
        for value in ('error', 'suspending', 'resuming', 'unsupported', 'active\nprivate-id', None,
                      {'status': 'ok', 'stdout': 'active', 'stderr': 'private-id'}):
            row = self.run_probe({('cat', CAM + '/power/runtime_status'): value})['clocks']['camcc_sun']
            self.assertEqual(row['runtime_status'], value if value in probe.STATES else 'unknown')
        for value in ('error', None):
            self.run_probe({('cat', MX + '/power/runtime_status'): value})


if __name__ == '__main__':
    unittest.main()
