# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_annibale_ipc_runtime as runtime


class TestMetadata(unittest.TestCase):
    def test_char_device_and_mixed_radix(self):
        test = runtime.compare_node
        self.assertEqual(test('21b0:fe:a', '254:10'), ('matched', (254, 10)))
        self.assertEqual(test('21b0:fe:a', '254:16')[0], 'device_number_mismatch')
        self.assertEqual(test('21b0:0:0', '0:0')[0], 'device_number_mismatch')
        self.assertEqual(test('a1ff:fe:a', '254:10')[0], 'wrong_file_type')
        for bad in (None, '', 'timeout', '254:10\n254:10'):
            self.assertEqual(test(bad, '254:10')[0], 'node_unverified')
            self.assertEqual(test('21b0:fe:a', bad)[0], 'sysfs_unverified')

    def test_other_product_stops_before_device_checks(self):
        with patch.object(runtime, 'execute', return_value={'status': 'ok', 'stdout': 'other'}) as run:
            with self.assertRaises(ValueError):
                runtime.inspect('adb', 'private-id')
            self.assertTrue(all(call.args[0][4] == 'getprop' for call in run.call_args_list))

    def scan(self, duplicate=False, blocked=False):
        ports = {row[3]: i for i, row in enumerate(runtime.CHANNELS)}
        self.assertEqual(len(ports), 17)
        if duplicate:
            ports['ims_dc_sub2'] = ports['ims_dc_sub1']

        def fake(cmd):
            self.assertEqual(cmd[:4], ['adb', '-s', 'private-id', 'shell'])
            path = Path(cmd[-1])
            if cmd[4] == 'getprop':
                value = 'annibale'
            elif cmd[4] == 'stat':
                self.assertEqual(cmd[5:-1], ['-c', '%f:%t:%T'])
                self.assertEqual(path.parent, Path('/dev'))
                value = '21b0:fe:%x' % ports[path.name]
            else:
                self.assertEqual(cmd[4], 'cat')
                self.assertTrue(str(path).startswith('/sys/'))
                if path.name == 'initstate':
                    self.assertIn(path.parent.name, runtime.MODULES)
                    value = 'live'
                else:
                    self.assertEqual(path.parent.parent, Path('/sys/class/glinkpkt'))
                    self.assertEqual(path.name, 'dev')
                    value = '254:%d' % ports[path.parent.name]
                if blocked:
                    return {'status': 'error', 'stdout': value, 'stderr': 'private-id'}
            return {'status': 'ok', 'stdout': value}

        with patch.object(runtime, 'execute', side_effect=fake):
            result = runtime.inspect('adb', 'private-id')
        self.assertNotIn('private-id', str(result))
        self.assertFalse(result['traffic_tested'])
        return result

    def test_complete_and_duplicated_device_numbers(self):
        self.assertEqual(self.scan()['matched_nodes'], 17)
        report = self.scan(duplicate=True)
        self.assertEqual(report['matched_nodes'], 15)
        for name in ('ims_dc_sub1', 'ims_dc_sub2'):
            self.assertEqual(report['nodes'][name], 'duplicate_device_number')

    def test_denied_commands_do_not_prove_absence(self):
        report = self.scan(blocked=True)
        self.assertEqual(set(report['module_initstate'].values()), {'unverified'})
        self.assertEqual(set(report['nodes'].values()), {'sysfs_unverified'})
        self.assertEqual(report['matched_nodes'], 0)
