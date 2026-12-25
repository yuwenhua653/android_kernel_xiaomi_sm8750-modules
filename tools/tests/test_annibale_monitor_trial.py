# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qualify_annibale_monitors as monitors


class MonitorTrialTests(unittest.TestCase):
    def test_cpuss_window_and_enabled_instance(self):
        key = '/soc/cpuss-sleep-stats@17850000'
        node = {'reg': bytes.fromhex('17850000 00004000'), 'compatible': b'qcom,cpuss-sleep-stats-v4\0'}
        monitors.check_cpuss({key: node}, lambda *_: True)
        for bad in ({}, {key: node, 'other': node}, {key: dict(node, reg=bytes(8))},
                    {key: dict(node, compatible=b'qcom,cpuss-sleep-stats-v3\0')}):
            with self.assertRaisesRegex(ValueError, 'CPUSS'):
                monitors.check_cpuss(bad, lambda *_: True)
        with self.assertRaisesRegex(ValueError, 'CPUSS'):
            monitors.check_cpuss({key: node}, lambda *_: False)

    def test_reject_stale_or_conflicting_candidates(self):
        entries = {name: {'depends': sorted(providers), 'path': name + '.ko',
                          'softdep': ['pre: qcom_scmi_client'] if name == 'memlat' else []}
                   for name, providers in monitors.EXTRA.items()}
        roms = {rom: {'vendor_boot': set(), 'vendor_dlkm': set(entries)} for rom in ('aosp', 'hyperos4')}
        report = {'modules': entries, 'vermagic': 'test'}

        def check(builtins=()):
            monitors.check_candidates(report, roms, set(builtins))

        def elf(path):
            return {'name': [path.stem], 'vermagic': ['test']}, dict.fromkeys(monitors.IMPORTS.get(path.stem, ()))

        with patch.object(monitors, 'module_info', elf):
            check()
            for name in ('mist', 'qcom_cpuss_sleep_stats', 'memlat'):
                with self.assertRaisesRegex(ValueError, 'built-in'):
                    check([name])
            report['vermagic'] = 'other'
            with self.assertRaisesRegex(ValueError, 'interfaces'):
                check()
            report['vermagic'] = 'test'
            roms['aosp']['vendor_boot'].add('memlat')
            with self.assertRaisesRegex(ValueError, 'placement'):
                check()
            roms['aosp']['vendor_boot'].clear()
            entries['bwmon']['depends'].append('mist')
            with self.assertRaisesRegex(ValueError, 'dependencies'):
                check()
            entries['bwmon']['depends'].pop()
            entries['memlat']['softdep'].clear()
            with self.assertRaisesRegex(ValueError, 'dependencies'):
                check()
