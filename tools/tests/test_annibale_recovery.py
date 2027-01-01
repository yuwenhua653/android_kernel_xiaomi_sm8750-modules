# SPDX-License-Identifier: GPL-2.0-only
"""Recovery dependency and ramdisk separation regressions."""
import hashlib
from itertools import product
from pathlib import Path
from unittest.mock import patch
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_recovery as recovery
from check_annibale_rom_paths import digest


def plan(early, late, edges, system=()):
    parts = {'vendor_boot': list(early), 'system_dlkm': list(system), 'vendor_dlkm': list(late)}
    return {'oss_profile': recovery.PROFILE, 'partitions': parts,
            'entries': [{'name': n, 'partition': p, 'destination': f'{p}/lib/modules/{n}.ko'}
                        for p in parts for n in parts[p]],
            'ordering_edges': [dict(before=a, after=b, kind=k) for a, b, k in edges]}


class RecoveryTests(unittest.TestCase):
    def test_stage_coverage_and_request_directions(self):
        test = plan(['first'], ['clock', 'phy', 'host', 'after', 'aux', 'other'],
                    [('clock', 'phy', 'board'), ('phy', 'host', 'soft-pre'),
                     ('host', 'aux', 'soft-post'), ('after', 'aux', 'hard'),
                     ('clock', 'other', 'hard')])
        def names(root):
            return [e['name'] for e in recovery.closure(test, (root,))]
        self.assertEqual(names('host'), ['first', 'clock', 'phy', 'host', 'after', 'aux'])
        self.assertEqual(names('aux'), ['first', 'after', 'aux'])
        with self.assertRaisesRegex(ValueError, 'missing recovery provider'):
            names('absent')

    def test_missing_or_misordered_inputs(self):
        for edge in [('late', 'early', 'hard'), ('none', 'late', 'hard'),
                     ('late', 'late', 'board'), ('early', 'late', 'unknown')]:
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                recovery.closure(plan(['early'], ['late'], [edge]), ['late'])
        with self.assertRaisesRegex(ValueError, 'system_dlkm'):
            recovery.closure(plan(['early'], ['late'], [('base', 'late', 'hard')], ['base']), ['late'])
        with self.assertRaisesRegex(ValueError, 'normal plan order'):
            recovery.closure(plan(['early'], ['late', 'late'], []), ['late'])

    def test_missing_vendor_or_unreviewed_pump_rejected(self):
        with self.assertRaisesRegex(ValueError, 'missing recovery provider'):
            recovery.selection(plan(['a'], recovery.BASE[:-1], []), False)
        for n in (*sorted(recovery.DEFERRED), 'goodix_core'):
            test = plan(['early'], [n, *recovery.BASE], [(n, 'msm_drm', 'board')])
            with self.subTest(name=n), self.assertRaises(ValueError):
                recovery.selection(test, False)

    def test_mitee_cannot_enter_recovery_as_a_provider(self):
        test = plan(['early'], ['mitee_dlkm', *recovery.BASE, *recovery.TOUCH],
                    [('mitee_dlkm', 'msm_drm', 'hard')])
        for touch in (True, False):
            with self.subTest(touch=touch), self.assertRaisesRegex(ValueError, 'mitee_dlkm is build-only'):
                recovery.selection(test, touch)

    def test_battery_readout_without_clients_that_wait_for_absent_voters(self):
        retained = {'mca_business_charger_comp', 'mca_business_battery_comp', 'mca_strategy_fg_comp',
                    'bq27z561', 'mca_connector_antiburn', 'mca_ibat_ocp_monitor', 'mca_vbat_ovp_monitor', 'bcl_soc'}
        waiting = {'mca_buckchg_jeita', 'mca_charger_thermal', 'mca_strategy_quickchg',
                   'mca_strategy_buckchg', 'mca_quick_wireless', 'mca_basic_wireless', 'sc8581'}
        self.assertTrue(waiting <= recovery.DEFERRED)
        test = plan(['early'], [*recovery.BASE, *waiting], [])
        _, _, report = recovery.selection(test, False)
        self.assertTrue(retained <= set(report['added']))
        self.assertFalse(waiting.intersection(report['added']))
        self.assertTrue(waiting <= set(test['partitions']['vendor_dlkm']))
        self.assertFalse(report['charging_qualified'])

    def test_usb_firmware_input_and_storage_config(self):
        flags = recovery.BUILTIN + ('SPI', 'SPI_MASTER', 'INPUT_TOUCHSCREEN')
        config = '\n'.join('CONFIG_' + n + '=y' for n in flags)
        recovery.check_config(config, True)
        for name in flags:
            changed = config.replace('CONFIG_' + name + '=y', 'CONFIG_' + name + '=m')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                recovery.check_config(changed, True)
            if name not in recovery.BUILTIN:
                recovery.check_config(changed, False)

    def test_reference_counts_are_by_unique_module_and_image(self):
        raw = b'a-b.ko\na-b.ko\nc.ko\nd.ko\n'
        with self.assertRaisesRegex(ValueError, 'unreviewed'):
            recovery.compare_reference(raw, {'a_b'}, {'a_b'})
        with patch.dict(recovery.REFERENCES, {hashlib.sha256(raw).hexdigest(): 'test'}):
            result = recovery.compare_reference(raw, {'a_b', 'added'}, {'a_b', 'added', 'd'})
        self.assertEqual((result['lines'], result['unique'], result['same_name_built'],
                          result['same_name_staged']), (4, 3, 2, 1))
        self.assertEqual(result['duplicates'], ['a_b'])
        self.assertEqual(result['outside_recovery_reference'], ['added'])
        self.assertEqual(result['built_not_staged'], ['d'])
        self.assertEqual(result['no_same_name_build'], ['c'])

    @patch('annibale_recovery_handoff.module_info')
    def test_copies_indexes_and_touch_opt_in(self, module_info):
        def metadata(path):
            if path.stem == 'goodix_core':
                return {'name': [path.stem], 'parmtype': ['recovery_coords:bool']}, {}
            self.assertEqual(path.stem, 'mca_business_charger_comp')
            return {'name': [path.stem], 'parmtype': ['recovery_no_buck:bool'] if modern else []}, {}
        module_info.side_effect = metadata
        test = plan(['early'], [*recovery.BASE, *recovery.TOUCH, 'unused'], [])
        for touch, modern in product((False, True), repeat=2):
            with self.subTest(touch=touch, modern=modern), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                report = {'modules': []}
                for e in test['entries']:
                    path = root / e['destination']
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(e['name'])
                    report['modules'].append(dict(e, installed_sha256=digest(path)))
                disk = root / recovery.RAMDISK
                (disk / 'modules.load').write_text('early.ko\n')
                copies, record = recovery.install(root, test, touch)
                report['recovery'] = record
                self.assertEqual(record['touch'], touch)
                options = disk / 'modules.options'
                self.assertEqual(options.exists(), touch or modern)
                expected = 'options goodix_core recovery_coords=1\n' if touch else ''
                if modern:
                    expected += 'options mca_business_charger_comp recovery_no_buck=1\n'
                if expected:
                    self.assertEqual(options.read_text(), expected)
                report['partitions'] = {'vendor_boot': {'module_options': expected.splitlines()}}
                self.assertEqual(record['module_count'], len(copies) + 1)
                self.assertNotIn('unused', record['added'])
                self.assertEqual('goodix_core' in record['added'], touch)
                self.assertEqual((disk / 'modules.load').read_bytes(), b'early.ko\n')
                self.assertTrue(all(e['partition'] == 'vendor_boot' for e in copies))
                (disk / 'modules.dep').write_text(''.join('/lib/modules/' + p.name + ':\n'
                                                        for p in disk.glob('*.ko')))
                (disk / 'modules.softdep').write_text('# none\n')
                self.assertEqual(len(recovery.validate(root, report, test)), record['module_count'])
                bad = dict(report, partitions={'vendor_boot': {'module_options': ['invalid']}})
                with self.assertRaisesRegex(ValueError, 'options metadata'):
                    recovery.validate(root, bad, test)
                with self.assertRaisesRegex(ValueError, 'unexpected recovery list'):
                    recovery.validate(root, {})
                with self.assertRaisesRegex(ValueError, 'closure differs'):
                    recovery.validate(root, dict(report, recovery=dict(record, touch=not touch)), test)
                (disk / 'msm_drm.ko').write_text('wrong bytes')
                with self.assertRaisesRegex(ValueError, 'different recovery module'):
                    recovery.validate(root, report, test)

    def test_early_soft_post_must_not_pull_a_recovery_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ('early.ko', 'pre.ko', 'late.ko')
            hard = '/lib/modules/early.ko:\n/lib/modules/pre.ko:\n/lib/modules/late.ko: /lib/modules/pre.ko\n'
            soft = 'softdep late pre: pre\n'
            test = plan(['early'], ['pre', 'late'],
                        [('pre', 'late', 'hard'), ('pre', 'late', 'soft-pre')])
            def check(dep, options):
                (root / 'modules.dep').write_text(dep)
                (root / 'modules.softdep').write_text(options)
                recovery.check_indexes(root, names, 1, test)
            check(hard, soft)
            for dep in (hard + hard, hard.splitlines()[0], hard.replace(' /lib/modules/pre.ko', ''),
                        hard.replace('early.ko:', 'early.ko: /lib/modules/late.ko'),
                        hard.replace(' /lib/modules/pre.ko', ' /vendor/lib/modules/pre.ko')):
                with self.subTest(dep=dep), self.assertRaises(ValueError):
                    check(dep, soft)
            for bad in ('', 'softdep early post: late', 'softdep late pre: unknown',
                        'softdep late pre:', 'softdep late pre: early'):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    check(hard, bad)


if __name__ == '__main__':
    unittest.main()
