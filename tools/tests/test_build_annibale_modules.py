# SPDX-License-Identifier: GPL-2.0-only
"""Shared driver sources must not escape or disappear from the snapshot."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_annibale_modules import (build_options, sha256, validate_stage, verify_board_interfaces,
                                    verify_camera_messenger, verify_sched_penalty, verify_synx_ipclite_test)

MAKE = shutil.which('make') or shutil.which('mingw32-make')


class IpcliteBuildTests(unittest.TestCase):
    def test_audio_profile_is_the_only_opt_in(self):
        for profile in ('media', 'platform', 'network', 'audio'):
            options = build_options(Path('kernel'), Path('stage'), profile)
            self.assertIn('CONFIG_DISABLE_TEST_MODULES=y', options)
            for setting in ('CONFIG_XIAOMI_ANNIBALE_IPCLITE_TEST=m', 'CONFIG_XIAOMI_ANNIBALE_CAMERA_MODULES=m',
                            'CONFIG_XIAOMI_ANNIBALE_NFC_SECURE=y'):
                self.assertEqual(setting in options, profile == 'audio')

    @unittest.skipUnless(MAKE, 'GNU make is needed to evaluate Kbuild')
    def test_synx_object_selection(self):
        repo = Path(__file__).resolve().parents[2]
        rules = ('include qcom/opensource/synx-kernel/msm/Kbuild\n'
                 '$(info selected=$(obj-m))\nselection:;\n')
        for sun, disable, opt_in, selected in [('y', 'y', 'm', True), ('y', 'y', '', False),
                                              ('n', 'y', 'm', False), ('n', 'n', '', True)]:
            result = subprocess.run([MAKE, '-f', '-', 'selection', f'CONFIG_ARCH_SUN={sun}',
                                     f'CONFIG_DISABLE_TEST_MODULES={disable}',
                                     f'CONFIG_XIAOMI_ANNIBALE_IPCLITE_TEST={opt_in}'],
                                    cwd=repo, input=rules, text=True, check=True, capture_output=True)
            objects = next(line.removeprefix('selected=').split() for line in result.stdout.splitlines()
                           if line.startswith('selected='))
            self.assertEqual(objects.count('synx/test/ipclite_test.o'), int(selected))

    def test_verified_artifact_and_provider(self):
        stage = Path('stage')
        expected = str(stage / 'qcom/opensource/synx-kernel/msm/synx/test/ipclite_test.ko')
        verify_synx_ipclite_test(stage, {'ipclite_test': {'path': expected, 'depends': ['ipclite']}})
        for modules in [{}, {'ipclite_test': {'path': expected, 'depends': []}},
                        {'ipclite_test': {'path': 'other/ipclite_test.ko', 'depends': ['ipclite']}}]:
            with self.assertRaisesRegex(ValueError, 'ipclite_test.ko'):
                verify_synx_ipclite_test(stage, modules)


class CameraAudioBuildTests(unittest.TestCase):
    @unittest.skipUnless(MAKE, 'GNU make is needed to evaluate Kbuild')
    def test_camera_object_selection(self):
        repo = Path(__file__).resolve().parents[2]
        camera = repo / 'qcom/opensource/camera-kernel'
        rules = ('include $(CAMERA_KERNEL_ROOT)/Kbuild\n'
                 '$(info selected=$(obj-m))\nselection:;\n')
        for sun, opt_in, walt in [('y', 'm', 'y'), ('y', 'm', 'n'), ('y', '', 'y'), ('n', 'm', 'y')]:
            result = subprocess.run([MAKE, '-f', '-', 'selection', f'CAMERA_KERNEL_ROOT={camera}',
                                     f'CONFIG_ARCH_SUN={sun}', f'CONFIG_MI_CAM_WALT={walt}',
                                     f'CONFIG_XIAOMI_ANNIBALE_CAMERA_MODULES={opt_in}'],
                                    cwd=repo, input=rules, text=True, check=True, capture_output=True)
            selected = next(line.removeprefix('selected=').split() for line in result.stdout.splitlines()
                            if line.startswith('selected='))
            enabled = sun == 'y' and opt_in == 'm'
            self.assertEqual(selected.count('drivers/cam_log/cameralog.o'), int(enabled))
            self.assertEqual(selected.count('drivers/cam_msger/cameramsger.o'), int(enabled))
            self.assertEqual(selected.count('drivers/mi_cam/mi_cam.o'), int(enabled and walt == 'y'))

    def test_camera_messenger_requires_all_hook_crcs_and_both_interfaces(self):
        stage = Path('stage')
        path = stage / 'qcom/opensource/camera-kernel/drivers/cam_msger/cameramsger.ko'
        modules = {'cameramsger': {'path': str(path)}}
        crc = {'android_rvh_is_cpu_allowed': 0x31048a99, 'android_rvh_can_migrate_task': 0x47b7bc68,
               'android_rvh_select_task_rq_fair': 0x5fa4e6b5, 'android_rvh_sched_newidle_balance': 0xb13f8066,
               'android_vh_binder_proc_transaction': 0x0b01d419, 'android_vh_binder_transaction_received': 0x36ae4490,
               'android_vh_f2fs_file_open': 0x1a3fc75f}
        imports = {'__tracepoint_' + name: value for name, value in crc.items()}
        strings = {'.rodata.str1.1': b'cam_msger\0cam_intentaware_fsys\0'}
        with patch('build_annibale_modules.module_info', return_value=({}, imports)), \
             patch('build_annibale_modules.sections', return_value=strings):
            verify_camera_messenger(stage, modules)
            for symbol in imports:
                with patch.dict(imports, {symbol: 0}), self.assertRaisesRegex(ValueError, 'mismatched'):
                    verify_camera_messenger(stage, modules)
            with patch.dict(strings, {'.debug_str': strings['.rodata.str1.1']}, clear=True):
                with self.assertRaisesRegex(ValueError, 'interface name'):
                    verify_camera_messenger(stage, modules)

    def test_sched_penalty_requires_hooks_and_both_post_dependencies(self):
        kout = Path('kernel')
        module = {'path': str(kout / 'kernel/sched/walt/sched-penalty.ko'), 'depends': [],
                  'softdep': ['post: sched-walt', 'post: msm_performance']}
        modules = {'sched_penalty': module}
        imports = dict.fromkeys(('__tracepoint_android_rvh_before_do_sched_yield',
                                 '__tracepoint_android_vh_exit_check', 'usleep_range_state', 'sched_clock'), 1)
        with patch('build_annibale_modules.module_info', return_value=({}, imports)):
            verify_sched_penalty(kout, modules)
            with patch.dict(module, {'softdep': ['post: sched-walt']}), self.assertRaisesRegex(ValueError, 'post'):
                verify_sched_penalty(kout, modules)
            del imports['usleep_range_state']
            with self.assertRaisesRegex(ValueError, 'usleep_range_state'):
                verify_sched_penalty(kout, modules)

    def test_stock_interfaces_require_real_provider_and_consumer_crcs(self):
        stage = Path('stage')
        paths = {
            'cameralog': 'camera-kernel/drivers/cam_log/cameralog.ko',
            'mi_cam': 'camera-kernel/drivers/mi_cam/mi_cam.ko',
            'lpass_cdc_dlkm': 'audio-kernel/asoc/codecs/lpass-cdc/lpass_cdc_dlkm.ko',
            'typec_analog_acc_dlkm': 'audio-kernel/asoc/codecs/typec_analog_acc_dlkm.ko',
            'sched_walt': 'kernel/sched-walt.ko', 'ucsi_qti_glink': 'kernel/ucsi_qti_glink.ko'}
        modules = {name: {'path': str(stage / 'qcom/opensource' / rel), 'depends': []}
                   for name, rel in paths.items()}
        modules['mi_cam']['depends'] = ['sched_walt']
        modules['lpass_cdc_dlkm']['depends'] = ['typec_analog_acc_dlkm']
        modules['typec_analog_acc_dlkm']['depends'] = ['ucsi_qti_glink']
        hooks = {'register_micam_cpu_cycles_calibration_hook': 0x7933f52a,
                 'unregister_micam_cpu_cycles_calibration_hook': 0xc3bd8897}
        exports = {'cameralog': {'camlog_send_message': 0x0b8a021c},
                   'mi_cam': {'micam_amu_data': 0x4e9fca51}, 'sched-walt': hooks.copy(),
                   'typec_analog_acc_dlkm': {'typec_analog_acc_init': 0x7c1d7f8e,
                                             'typec_analog_acc_exit': 0x45ae14a5},
                   'ucsi_qti_glink': {'register_ucsi_glink_notifier': 0x0d7eb52b,
                                      'unregister_ucsi_glink_notifier': 0x44627504}}
        imports = {'mi_cam': hooks.copy(), 'lpass_cdc_dlkm': exports['typec_analog_acc_dlkm'].copy(),
                   'typec_analog_acc_dlkm': exports['ucsi_qti_glink'].copy()}
        with patch('build_annibale_modules.exports', side_effect=lambda p: exports[p.stem]), \
             patch('build_annibale_modules.module_info', side_effect=lambda p: ({}, imports[p.stem])):
            verify_board_interfaces(stage, modules, True)
            verify_board_interfaces(stage, {k: v for k, v in modules.items() if k != 'mi_cam'}, False)
            for table in (exports, imports):
                for name, symbols in table.items():
                    for symbol in list(symbols):
                        with self.subTest(table=name, symbol=symbol), patch.dict(symbols, {symbol: 0}):
                            with self.assertRaisesRegex(ValueError, symbol):
                                verify_board_interfaces(stage, modules, True)


class SourceSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source'
        self.stage = self.root / 'stage'
        (self.source / 'driver').mkdir(parents=True)
        (self.source / 'variant').mkdir()
        (self.source / 'driver/api.c').write_text('original source\n')
        (self.source / 'variant/driver').symlink_to('../driver/', target_is_directory=True)
        self.sources = {'driver/api.c': sha256(self.source / 'driver/api.c')}
        self.links = {'variant/driver': '../driver/'}

    def test_preserved_shared_source_and_tampering(self):
        shutil.copytree(self.source, self.stage, symlinks=True)
        validate_stage(self.stage, self.sources, self.links)
        (self.stage / 'variant/driver/api.c').write_text('changed through alias\n')
        with self.assertRaisesRegex(ValueError, 'staged source differs'):
            validate_stage(self.stage, self.sources, self.links)

    def test_dereferenced_directory_cannot_bypass_snapshot(self):
        shutil.copytree(self.source, self.stage, symlinks=False)
        with self.assertRaisesRegex(ValueError, 'staged symlink differs'):
            validate_stage(self.stage, self.sources, self.links)

    def test_changed_target_rejected_even_with_identical_bytes(self):
        shutil.copytree(self.source, self.stage, symlinks=True)
        shutil.copytree(self.stage / 'driver', self.stage / 'other')
        (self.stage / 'variant/driver').unlink()
        (self.stage / 'variant/driver').symlink_to('../other/')
        with self.assertRaisesRegex(ValueError, 'staged symlink differs'):
            validate_stage(self.stage, self.sources, self.links)

    def test_external_symlink_target_rejected(self):
        shutil.copytree(self.source, self.stage, symlinks=True)
        (self.stage / 'variant/driver').unlink()
        # Resolve to an existing directory outside stage, with the recorded target.
        target = '../../source/driver'
        (self.stage / 'variant/driver').symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'escapes build'):
            validate_stage(self.stage, self.sources, {'variant/driver': target})


if __name__ == '__main__':
    unittest.main()
