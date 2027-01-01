# SPDX-License-Identifier: GPL-2.0-only
import hashlib
import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_annibale_normal_boot import select
from prepare_annibale_boot_candidate import assemble
import capture_annibale_boot_readiness as capture


def record(name, path, sha):
    return {'name': name, 'paths': [path], 'sha256': sha}


class ProviderSelection(unittest.TestCase):
    def test_recovery_and_flatten_are_not_normal_providers(self):
        rows = [record('x', 'recovery/lib/modules/x.ko', '1'),
                record('x', 'system_dlkm/flatten/lib/modules/x.ko', '2'),
                record('x', 'vendor_dlkm/lib/modules/x.ko', '3')]
        selected, conditions, errors = select(rows, [])
        self.assertEqual(selected['x']['sha256'], '3')
        self.assertFalse(conditions or errors)

    def test_zram_needs_actual_early_load_evidence(self):
        rows = [record('zram', 'vendor_boot/lib/modules/zram.ko', '1'),
                record('zram', 'system_dlkm/lib/modules/r/zram.ko', '2')]
        selected, conditions, errors = select(rows, ['zram'])
        self.assertEqual(selected['zram']['sha256'], '1')
        self.assertEqual(len(conditions), 1)
        self.assertFalse(errors)
        self.assertTrue(select(rows, [])[2])
        self.assertEqual(len(rows), 2)  # inventory is not silently rewritten

    def test_unknown_duplicate_and_extra_variant_fail_closed(self):
        rows = [record('x', 'vendor_boot/lib/modules/x.ko', '1'),
                record('x', 'vendor_dlkm/lib/modules/x.ko', '2')]
        self.assertTrue(select(rows, ['x'])[2])
        rows = [record('zram', r['paths'][0], r['sha256']) for r in rows]
        rows.append(record('zram', 'system_dlkm/lib/modules/zram.ko', '3'))
        self.assertTrue(select(rows, ['zram'])[2])


class Candidate(unittest.TestCase):
    def setUp(self):
        self.stock = bytearray(32768)
        self.stock[:8] = b'ANDROID!'
        struct.pack_into('<4I', self.stock, 8, 64, 0, 0, 1584)
        struct.pack_into('<I', self.stock, 40, 4)
        self.stock[4096 + 56:4096 + 60] = b'ARMd'
        struct.pack_into('>4sIIQQQ', self.stock, len(self.stock) - 64,
                         b'AVBf', 1, 0, 8192, 8192, 256)
        self.kernel = bytearray(4100)
        self.kernel[56:60] = b'ARMd'

    def build(self):
        return assemble(self.stock, self.kernel, hashlib.sha256(self.stock).hexdigest(),
                        hashlib.sha256(self.kernel).hexdigest())

    def test_only_kernel_size_header_field_changes(self):
        image, report = self.build()
        self.assertEqual(image[:8], self.stock[:8])
        self.assertEqual(image[12:4096], self.stock[12:4096])
        self.assertEqual(image[4096:8196], self.kernel)
        self.assertEqual(len(image) % 4096, 0)
        self.assertNotEqual(image[-64:-60], b'AVBf')
        self.assertFalse(report['flash_ready'])

    def test_reject_wrong_hash_even_for_valid_layout(self):
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            assemble(self.stock, self.kernel)

    def test_reject_ramdisk_signature_version_reserved_and_compressed_kernel(self):
        original = bytes(self.stock)
        for offset, value in ((12, 1), (1580, 1), (40, 3), (24, 1)):
            self.stock[:] = original
            struct.pack_into('<I', self.stock, offset, value)
            with self.assertRaises(ValueError):
                self.build()
        self.stock[:] = original
        self.kernel[56:60] = b'xxxx'
        with self.assertRaises(ValueError):
            self.build()

    def test_reject_truncated_avb_extent(self):
        struct.pack_into('>Q', self.stock, len(self.stock) - 64 + 28, 999999)
        with self.assertRaises(ValueError):
            self.build()


class ReadOnlyCapture(unittest.TestCase):
    def test_device_selection_rejects_unauthorized_multiple_and_absent(self):
        self.assertEqual(capture.choose_device('List of devices attached\nABC device\n'), 'ABC')
        for rows in ('', 'ABC unauthorized', 'ABC offline', 'ABC sideload',
                     'A device\nB device', 'A device\nB recovery'):
            with self.assertRaises(ValueError):
                capture.choose_transport('List of devices attached\n' + rows, allow_recovery=True)
            with self.assertRaises(ValueError):
                capture.choose_device('List of devices attached\n' + rows)
        recovery = 'List of devices attached\nABC recovery\n'
        with self.assertRaises(ValueError):
            capture.choose_device(recovery)
        self.assertEqual(capture.choose_transport(recovery, allow_recovery=True), ('ABC', 'recovery'))
        with self.assertRaises(ValueError):
            capture.choose_transport('ABC device\nDEF recovery', allow_recovery=True)

    def test_phase_uses_runtime_evidence_not_loader_flags(self):
        phase = capture.boot_phase
        self.assertEqual(phase({}, 'recovery'), 'recovery')
        self.assertEqual(phase({'init.svc.recovery': 'running'}, 'device'), 'recovery')
        self.assertEqual(phase({'ro.boot.mode': 'recovery'}, 'device'), 'recovery')
        self.assertEqual(phase({'init.svc.fastbootd': 'running'}, 'recovery'), 'fastbootd')
        self.assertEqual(phase({'ro.bootmode': 'charger'}, 'device'), 'charger')
        self.assertEqual(phase({'init.svc.zygote': 'running'}, 'device'), 'android_starting')
        self.assertEqual(phase({'sys.boot_completed': '1', 'vendor.all.modules.ready': ''}, 'device'),
                         'android_boot_completed')
        self.assertEqual(phase({'vendor.all.modules.ready': '1', 'ro.boot.force_normal_boot': '1',
                                'init.svc.fastbootd': 'stopped'}, 'device'), 'unknown')
        self.assertEqual(phase({'sys.boot_completed': '1'}, 'recovery'), 'conflicting')
        self.assertEqual(phase({'init.svc.fastbootd': 'running', 'ro.boot.mode': 'charger'}, 'device'),
                         'conflicting')

    def test_mixed_build_and_conflicting_device_do_not_match(self):
        baseline = Path(__file__).resolve().parents[2] / 'Documentation/xiaomi/annibale-os406-live-baseline.json'
        props = json.loads(baseline.read_bytes())['identity']
        self.assertTrue(capture.assess(props, [])['firmware_matches_baseline'])
        props['ro.vendor.build.fingerprint'] = 'other'
        self.assertFalse(capture.assess(props, [])['firmware_matches_baseline'])
        self.assertTrue(capture.matches_device({'ro.product.vendor.device': 'annibale'}))
        self.assertFalse(capture.matches_device({'ro.product.odm.device': 'annibale'}))
        for name in ('ro.product.vendor.device', 'ro.product.odm.device'):
            values = {**props, name: 'other'}
            def fake(argv):
                self.assertEqual(argv[4], 'getprop')
                return {'status': 'ok', 'stdout': values.get(argv[-1], ''), 'stderr': ''}
            with patch.object(capture, 'execute', fake):
                report = capture.capture('adb', 'TEST_SERIAL')
            self.assertFalse(report['assessment']['device_matches'])

    def test_binding_pairs_require_both_addresses_on_the_same_driver_and_bus(self):
        result = capture.driver_bindings({'tfa98xx': '2-0036\n3-0034', 'sipa': '7-006e\n7-006c',
                                         'sc8581_charger_pump': 'bind\nunbind'})
        self.assertFalse(result['tfa98xx_pair_bound'])
        self.assertTrue(result['sipa_pair_bound'])
        self.assertFalse(result['pump_driver_bound_at_006e'])
        result = capture.driver_bindings({'tfa98xx': '4-0036\n4-0034', 'sipa': None,
                                         'sc8581_charger_pump': '8-006e'})
        self.assertTrue(result['tfa98xx_pair_bound'])
        self.assertIsNone(result['sipa_pair_bound'])
        self.assertTrue(result['pump_driver_bound_at_006e'])
        self.assertEqual(result['pump_model'], 'unknown')
        self.assertFalse(result['amplifier_hardware_verified'])

    def test_pump_identity_requires_an_exact_successful_driver_read(self):
        for model in ('SC8585', 'SY6541'):
            self.assertEqual(capture.pump_identity('ok', model), {
                'pump_model': model, 'pump_model_status': 'identified_in_driver',
                'charging_qualified': False})
        for value in ('unknown', 'read_error', 'conflicting'):
            self.assertEqual(capture.pump_identity('ok', value), {
                'pump_model': 'unknown', 'pump_model_status': value, 'charging_qualified': False})
        for status, value in [('timeout', 'SY6541'), ('error', 'SC8585'), ('ok', ''),
                              ('ok', 'SC8585\nSY6541'), ('ok', 'sy6541'), ('ok', 'SC8581'),
                              ('ok', 'sc8585_master'), ('ok', '0x85'), ('ok', 'SY6541\0')]:
            with self.subTest(status=status, value=value):
                self.assertEqual(capture.pump_identity(status, value), {
                    'pump_model': 'unknown', 'pump_model_status': 'unknown',
                    'charging_qualified': False})

    def test_cached_master_model_does_not_require_a_binding_or_reveal_raw_text(self):
        driver = '/sys/bus/i2c/drivers/sc8581_charger_pump'
        for links, status, value, model, state in (
                ('4-006e', 'ok', 'SC8585', 'SC8585', 'identified_in_driver'),
                ('', 'ok', 'SY6541', 'SY6541', 'identified_in_driver'),
                ('4-006e', 'ok', 'read_error', 'unknown', 'read_error'),
                ('4-006e', 'ok', 'conflicting', 'unknown', 'conflicting'),
                ('4-006e', 'ok', 'Private SY6541', 'unknown', 'unknown'),
                ('4-006e', 'error', 'SC8585', 'unknown', 'unknown'),
                ('4-006e', 'error', '', 'unknown', 'unknown')):
            calls = []
            def fake(argv):
                calls.append(argv[4:])
                if argv[-1] == driver + '/master_model':
                    return {'status': status, 'stdout': value, 'stderr': 'Private'}
                fields = {'ro.product.device': 'annibale', driver: links,
                          '/sys/bus/i2c/drivers/sipa': '7-006e\n7-006c'}
                return {'status': 'ok', 'stdout': fields.get(argv[-1], ''), 'stderr': ''}

            with self.subTest(value=value, status=status), patch.object(capture, 'execute', fake):
                report = capture.capture('adb', 'TEST_SERIAL')
                self.assertEqual([cmd for cmd in calls if cmd[0] == 'cat' and '/i2c/' in cmd[-1]],
                                 [['cat', driver + '/master_model']])
                self.assertEqual(report['queries']['master_model'], {'status': status, 'stderr': ''})
                self.assertNotIn('Private', json.dumps(report))
                result = report['assessment']['driver_bindings']
                self.assertIs(result['pump_driver_bound_at_006e'], bool(links))
                self.assertEqual(result['pump_model'], model)
                self.assertEqual(result['pump_model_status'], state)
                self.assertFalse(result['charging_qualified'])
                self.assertFalse(report['assessment']['flash_ready'])

    def test_recovery_option_in_android_or_charger_is_flagged(self):
        for phase, props in [('android_starting', {'init.svc.zygote': 'running'}),
                             ('android_boot_completed', {'sys.boot_completed': '1'}),
                             ('charger', {'ro.bootmode': 'charger'}),
                             ('recovery', {'ro.bootmode': 'recovery'}),
                             ('fastbootd', {'init.svc.fastbootd': 'running'}),
                             ('conflicting', {'ro.bootmode': 'charger', 'sys.boot_completed': '1'}),
                             ('unknown', {})]:
            for coords, no_buck in [('Y', 'N'), ('N', 'Y'), ('', ''), ('Y', 'Private')]:
                def fake(argv):
                    fields = {'ro.product.device': 'annibale', **props,
                              '/sys/module/goodix_core/parameters/recovery_coords': coords,
                              '/sys/module/mca_business_charger_comp/parameters/recovery_no_buck': no_buck}
                    return {'status': 'ok', 'stdout': fields.get(argv[-1], ''), 'stderr': ''}
                with patch.object(capture, 'execute', fake):
                    report = capture.capture('adb', 'TEST_SERIAL')
                self.assertNotIn('Private', json.dumps(report))
                result = report['assessment']
                self.assertEqual(result['boot_phase'], phase)
                for group, name, raw in [('touch', 'recovery_coords', coords),
                                         ('charger', 'recovery_no_buck', no_buck)]:
                    expected = {'Y': True, 'N': False}.get(raw)
                    self.assertIs(result[group][name], expected)
                    if phase in ('recovery', 'fastbootd', 'unknown', 'conflicting'):
                        expected = None
                    self.assertIs(result[group]['unexpected_' + name], expected)
                self.assertFalse(result['flash_ready'])

    def test_r78_missing_no_buck_is_unknown_even_with_charger_module_loaded(self):
        def fake(argv):
            if argv[-1] == '/sys/module/mca_business_charger_comp/parameters/recovery_no_buck':
                return {'status': 'error', 'returncode': 1, 'stdout': '', 'stderr': 'No such file'}
            fields = {'ro.product.device': 'annibale', 'sys.boot_completed': '1',
                      '/proc/modules': 'mca_business_charger_comp 123 0 - Live 0xff',
                      '/sys/module/goodix_core/parameters/recovery_coords': 'N'}
            return {'status': 'ok', 'stdout': fields.get(argv[-1], ''), 'stderr': ''}
        with patch.object(capture, 'execute', fake):
            report = capture.capture('adb', 'TEST_SERIAL')
        self.assertEqual(report['queries']['recovery_no_buck'],
                         {'status': 'error', 'returncode': 1, 'stderr': ''})
        result = report['assessment']
        self.assertTrue(result['charger']['mca_business_charger_comp_listed'])
        self.assertIsNone(result['charger']['recovery_no_buck'])
        self.assertIsNone(result['charger']['unexpected_recovery_no_buck'])
        self.assertIs(result['touch']['unexpected_recovery_coords'], False)
        self.assertFalse(result['flash_ready'])

    def test_recovery_probe_never_implies_input_success_or_exposes_private_output(self):
        def fake(argv):
            cmd, *args = argv[4:]
            raw = {
                'ro.product.device': 'annibale',
                '/sys/class/input/input*/name': 'goodix_ts\nGoodix Private keyboard\nfts-Private',
                '/sys/module/goodix_core/parameters/recovery_coords': 'Y',
                '/sys/module/mca_business_charger_comp/parameters/recovery_no_buck': 'Y',
                '/proc/modules': 'goodix_core 123 0 - Live 0xff\nxiaomi_touch 456 0 - Loading 0xfe',
                '/proc/mounts': 'dev /data f2fs rw 0 0',
                '/sys/bus/i2c/drivers/sipa': '3-006c\n3-006e\nPrivate',
            }.get(argv[-1], '')
            return {'status': 'error' if failed and cmd != 'getprop' else 'ok',
                    'stdout': raw, 'stderr': 'Private transport error'}

        for failed in (False, True):
            with patch.object(capture, 'execute', fake):
                report = capture.capture('adb', 'TEST_SERIAL', transport='recovery')
            self.assertNotIn('Private', json.dumps(report))
            self.assertEqual(report['loaded_module_names'], [] if failed else ['goodix_core'])
            self.assertEqual(report['touch_input_names'], [] if failed else ['goodix_ts'])
            result = report['assessment']
            self.assertEqual(result['boot_phase'], 'recovery')
            self.assertFalse(result['flash_ready'])
            self.assertEqual(result['userdata_check'], 'needs_review' if failed else 'f2fs_observed')
            self.assertIs(result['driver_bindings']['sipa_pair_bound'], None if failed else True)
            for field in ('goodix_core_listed', 'goodix_ts_name_seen', 'recovery_coords'):
                self.assertIs(result['touch'][field], None if failed else True)
            self.assertFalse(result['touch']['coordinate_events_verified'])
            self.assertIs(result['charger']['mca_business_charger_comp_listed'], None if failed else False)
            self.assertIs(result['charger']['recovery_no_buck'], None if failed else True)
            self.assertIsNone(result['charger']['unexpected_recovery_no_buck'])

    def test_mount_filter_and_mifs_gate(self):
        rows = capture.filtered_mounts('/dev/a /data mifs rw,x 0 0\n'
                                       '/dev/b /storage/private f2fs rw 0 0\n')
        self.assertEqual(rows, [{'mountpoint': '/data', 'filesystem': 'mifs', 'read_only': False}])
        self.assertEqual(capture.assess({}, rows)['userdata_check'], 'blocked_mifs_not_in_candidate')
        self.assertEqual(capture.assess({}, [])['userdata_check'], 'needs_review')
        self.assertFalse(capture.assess({}, rows)['flash_ready'])

    def test_queries_are_read_only_and_strip_private_transport_and_module_addresses(self):
        calls = []
        def fake(argv):
            calls.append(argv)
            command = argv[4:]
            value = ''
            if command[0] == 'getprop':
                value = 'annibale' if command[1] == 'ro.product.device' else ''
            elif command == ['cat', '/proc/mounts']:
                value = '/dev/a /data f2fs rw 0 0'
            elif command == ['cat', '/proc/modules']:
                value = 'goodix_core 123 0 - Live 0xffffff00112233'
            elif command == ['cat', '/sys/class/input/input*/name']:
                value = 'goodix_ts\nAlice personal keyboard'
            elif command == ['ls', '-ldnZ', '/dev/mi_cam_sched']:
                value = 'crw-rw-rw- 1 0 0 u:object_r:micam_sched_device:s0 240, 0 /dev/mi_cam_sched'
            elif command == ['ls', '-ldnZ', '/dev/camlog']:
                return {'status': 'error', 'stdout': '', 'stderr': 'Permission denied'}
            return {'status': 'ok', 'stdout': value, 'stderr': 'SERIAL_TEST'}
        with patch.object(capture, 'execute', fake):
            report = capture.capture('adb', 'SERIAL_TEST')
        encoded = json.dumps(report)
        self.assertNotIn('SERIAL_TEST', encoded)
        self.assertNotIn('Alice', encoded)
        self.assertNotIn('ffffff00112233', encoded)
        self.assertEqual(report['loaded_module_names'], ['goodix_core'])
        self.assertEqual(report['touch_input_names'], ['goodix_ts'])
        self.assertIn('micam_sched_device:s0', report['queries']['mi_cam_sched_node']['stdout'])
        self.assertEqual(report['queries']['camlog_node']['status'], 'error')
        self.assertFalse(report['assessment']['flash_ready'])
        for module in ('goodix_core', 'xiaomi_touch'):
            self.assertIn(['adb', '-s', 'SERIAL_TEST', 'shell', 'sha256sum',
                           '/lib/modules/' + module + '.ko'], calls)
        for module in ('mi_cam', 'cameralog', 'cameramsger', 'goodix_core', 'xiaomi_touch'):
            self.assertIn(['adb', '-s', 'SERIAL_TEST', 'shell', 'sha256sum',
                           '/vendor/lib/modules/' + module + '.ko'], calls)
        self.assertTrue(all(c[3] == 'shell' and c[4] in
                            {'getprop', 'uname', 'getenforce', 'cat', 'sha256sum', 'ls'} for c in calls))
        self.assertEqual({tuple(c[4:]) for c in calls if c[4] == 'ls'},
                         {('ls', '-ldnZ', path) for path in
                          ('/dev/mi_cam_sched', '/dev/camlog', '/dev/cam_msger', '/dev/cam_intentaware_fsys')} |
                         {('ls', '-1', '/sys/bus/i2c/drivers/' + name) for name in
                          ('tfa98xx', 'sipa', 'sc8581_charger_pump')})
        self.assertEqual([c[-1] for c in calls if c[4] == 'cat' and '/parameters/' in c[-1]],
                         ['/sys/module/module/parameters/sig_enforce',
                          '/sys/module/goodix_core/parameters/recovery_coords',
                          '/sys/module/mca_business_charger_comp/parameters/recovery_no_buck'])


if __name__ == '__main__':
    unittest.main()
