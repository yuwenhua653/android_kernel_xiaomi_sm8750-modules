# SPDX-License-Identifier: GPL-2.0-only
"""No adb or attached phone required. Exercise only simulated responses."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from posixpath import dirname, relpath
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_annibale_observers_runtime as runtime


RELEASE = '6.6.144-4k-g123456789abc'
PROC = ('adsp_sleepmon 100 0 - Live 0x00000000 (OE)\n'
        'llcc_perfmon 150 1 other, Live 0xabcde\n'
        'private_device 500 0 - Live 0xdeadbeef')
MODULES = ('adsp_sleepmon', 'llcc_perfmon')
PLATFORM = '/sys/bus/platform'
PRODUCT = ('getprop', 'ro.product.device')
VENDOR = ('getprop', 'ro.product.vendor.device')
VERSION = ('uname', '-r')
LIST = ('cat', '/proc/modules')


def capture():
    # These are also the complete allowed ADB requests. In particular there
    # is no device enumeration, debugfs, counter, /dev or PM attribute read.
    rows = {VENDOR: 'annibale', PRODUCT: 'generic', VERSION: RELEASE, LIST: PROC}
    for name, drv, physical, path in (
            ('adsp_sleepmon', 'adsp_sleepmon', '/sys/devices/platform/soc/soc:adsp-sleepmon',
             '/soc/adsp-sleepmon'),
            ('llcc_perfmon', 'qcom_llcc_perfmon',
             '/sys/devices/platform/soc/24800000.cache-controller/24800000.cache-controller:llcc_perfmon',
             '/soc/cache-controller@24800000/llcc_perfmon')):
        module = '/sys/module/' + name
        driver = PLATFORM + '/drivers/' + drv
        module_driver = module + '/drivers/platform:' + drv
        device = physical.rsplit('/', 1)[1]
        dev = PLATFORM + '/devices/' + device
        rows[('cat', module + '/initstate')] = 'live'
        rows[('readlink', driver + '/module')] = relpath(module, driver)
        rows[('readlink', module_driver)] = relpath(driver, dirname(module_driver))
        rows[('readlink', dev)] = relpath(physical, dirname(dev))
        rows[('readlink', driver + '/' + device)] = relpath(physical, driver)
        rows[('readlink', dev + '/driver')] = relpath(driver, physical)
        rows[('readlink', dev + '/of_node')] = relpath('/sys/firmware/devicetree/base' + path, physical)
        rows[('stat', '-c', '%f', dev + '/power')] = '41ed'
    return rows


class TestObserverRuntime(unittest.TestCase):
    def run_probe(self, changes=None, status=0):
        rows = capture()
        if changes:
            self.assertLessEqual(set(changes), set(rows))
            rows.update(changes)
        calls = []

        def fake(cmd):
            self.assertEqual(cmd[:3], ['adb-test', '-d', 'shell'])
            key = tuple(cmd[3:])
            self.assertIn(key, rows)
            calls.append(key)
            value = rows[key]
            if isinstance(value, list):
                value = value.pop(0)
            if value is None:
                return {'status': 'error', 'stdout': 'live', 'stderr': 'denied private-id'}
            return {'status': 'ok', 'stdout': value, 'stderr': ''}

        out, err = StringIO(), StringIO()
        with patch.object(runtime, 'execute', side_effect=fake), \
                patch.object(runtime, 'expected_release', return_value=RELEASE), \
                patch.object(sys, 'argv', ['probe', '--adb', 'adb-test']), \
                redirect_stdout(out), redirect_stderr(err):
            if status:
                with self.assertRaises(SystemExit) as caught:
                    runtime.main()
                self.assertEqual(caught.exception.code, status)
            else:
                runtime.main()
        for private in ('private-id', 'private_device', '0xdeadbeef', RELEASE):
            self.assertNotIn(private, out.getvalue() + err.getvalue())
        if status == 1:
            self.assertEqual(out.getvalue(), '')
            return calls
        report = json.loads(out.getvalue())
        self.assertFalse(report['pm_behavior_tested'])
        self.assertFalse(report['hardware_verified'])
        self.assertEqual(report['metadata_complete'], status == 0)
        return report['observers']

    def test_both_bound_and_no_hardware_queries(self):
        records = self.run_probe()
        self.assertEqual(set(records), set(MODULES))
        for row in records.values():
            self.assertEqual(row['evidence'], 'bound')
            self.assertEqual(row['power_directory'], 'present')

    def test_wrong_product_stops_early_and_target_switch_stops_reporting(self):
        for vendor, product in [('other', 'annibale'), (None, None), (None, 'other')]:
            calls = self.run_probe({VENDOR: vendor, PRODUCT: product}, 1)
            self.assertEqual(set(calls), {PRODUCT, VENDOR})
        self.run_probe({VENDOR: ['annibale', 'other']}, 1)

    def test_permission_denied_is_unknown_not_absent(self):
        blocked = {key: None for key in capture() if key[0] != 'getprop'}
        for row in self.run_probe(blocked, 2).values():
            self.assertEqual(row['evidence'], 'unknown')
            self.assertEqual(row['power_directory'], 'unknown')

    def test_module_only_and_registered_without_device(self):
        links = {key: None for key in capture() if key[0] == 'readlink'}
        for row in self.run_probe(links, 2).values():
            self.assertEqual(row['evidence'], 'partial')
        members = {key: None for key in links if not
                   (key[1].endswith('/module') or key[1].startswith('/sys/module/'))}
        for row in self.run_probe(members, 2).values():
            self.assertEqual(row['evidence'], 'registered')

    def test_wrong_driver_module_or_duplicate_device(self):
        for key in (k for k in capture() if k[0] == 'readlink'):
            with self.subTest(key=key):
                rows = self.run_probe({key: '/sys/private-id/elsewhere'}, 2)
                self.assertEqual(sorted(x['evidence'] for x in rows.values()), ['bound', 'inconsistent'])

    def test_transition_or_malformed_module_is_incomplete(self):
        for data in (PROC.replace('Live', 'Loading'), PROC.replace('Live', 'Unloading'),
                     PROC + '\n' + PROC, PROC.splitlines()[0], PROC.replace('Live', 'live'),
                     PROC.replace('0x00000000', ''), '', None):
            with self.subTest(proc=data):
                self.run_probe({LIST: [PROC, data]}, 2)
        for init in ('coming', 'going', 'live\nprivate-id', None):
            self.run_probe({('cat', '/sys/module/llcc_perfmon/initstate'): init}, 2)

    def test_release_unavailable_mismatched_or_changed(self):
        for version in (None, 'wrong-private-id', [RELEASE, 'other'], [None, RELEASE]):
            self.run_probe({VERSION: version}, 2)

    def test_pm_directory_must_be_a_directory(self):
        path = PLATFORM + '/devices/soc:adsp-sleepmon/power'
        for mode, expected in [('81a4', 'wrong_type'), (None, 'unknown'), ('41ed\nout', 'unknown')]:
            row = self.run_probe({('stat', '-c', '%f', path): mode}, 2)['adsp_sleepmon']
            self.assertEqual(row['evidence'], 'bound')
            self.assertEqual(row['power_directory'], expected)

    def test_no_usable_pin_cannot_match(self):
        with patch.object(runtime, 'PINS') as pins:
            for raw in (b'{}', b'bad', b'{"kernel": {"commit": "123456789abc"}}'):
                pins.read_bytes.return_value = raw
                self.assertIsNone(runtime.expected_release())
            pins.read_bytes.return_value = json.dumps({'kernel': {'commit': '123456789abc' + '0' * 28}}).encode()
            self.assertEqual(runtime.expected_release(), RELEASE)
