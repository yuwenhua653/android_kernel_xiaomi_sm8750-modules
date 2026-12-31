# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the device conversion with one generated kernel handoff."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_annibale_continuation as device
from annibale_recovery_handoff import (CHARGER, RAMDISK, RECOVERY_AUDIO, RECOVERY_RC,
                                       TOUCH_MODULES, TOUCH_OPTIONS, TOUCH_RC)
from check_annibale_rom_paths import digest
from prepare_annibale_rom_handoff import UEVENTD
from stage_annibale_android import loader, write_make_example


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ref = self.root / 'reference'
        self.bundle = self.root / 'bundle'
        self.handoff = self.bundle / 'handoff'
        self.audio = tuple(name + '.ko' for name in RECOVERY_AUDIO)
        inputs = {
            'BoardConfig.mk': 'androidboot.load_modules_parallel=true\n# Kernel prebuilt\n# Partitions\n'
                              'include device/qcom/sepolicy_vndr/SEPolicy.mk\n',
            'device.mk': 'PRODUCT_PACKAGES += init.recovery.qcom.rc charger_fw_fstab.qti\n'
                         'PRODUCT_COPY_FILES += $(LOCAL_PATH)/rootdir/etc/fstab.qcom:'
                         '$(TARGET_COPY_OUT_VENDOR_RAMDISK)/first_stage_ramdisk/fstab.qcom\n',
            'proprietary-files.txt': 'vendor/bin/system_dlkm_modprobe.sh\nvendor/bin/vendor_modprobe.sh\n'
                                     'vendor/etc/init/hw/init.qti.kernel.rc\n',
            'rootdir/Android.bp': 'src: "etc/fstab.qcom",\n', UEVENTD: '',
            CHARGER: 'modem /vendor/firmware_mnt vfat ro wait,slotselect\n',
            RECOVERY_RC: 'on early-init\n' + ''.join('    insmod /vendor/lib/modules/' + name + '\n'
                                                     for name in self.audio) + '\non init\non fs\n'
                         '    mount_all /vendor/etc/charger_fstab.qti --early\n'}
        for name, text in inputs.items():
            path = self.ref / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.enterContext(patch.object(device, 'CHARGER_SHA256', digest(self.ref / CHARGER)))
        self.inventory = self.enterContext(patch.object(device.runtime, 'handoff_inventory'))
        self.enterContext(patch('annibale_recovery_handoff.module_info',
                                return_value=({'name': ['goodix_core'], 'parmtype': ['recovery_coords:bool']}, {})))

    def record(self):
        (self.bundle / 'validation.json').write_text(json.dumps(self.report))
        manifest = {p.relative_to(self.bundle).as_posix(): {'sha256': digest(p), 'size': p.stat().st_size}
                    for p in self.bundle.rglob('*') if p.is_file() and p.name != 'manifest.json'}
        (self.bundle / 'manifest.json').write_text(json.dumps(manifest))

    def make_bundle(self, *, recovery=True, touch=False):
        for name in ('Modules.mk', 'Android.bp', 'Product.mk', 'BoardConfig.mk', 'Image', 'dtbo.img',
                     'dtbs/annibale.dtb', 'kernel-headers/Makefile', 'kernel-headers/include/asm/unistd.h',
                     'kernel-headers/include/linux/version.h'):
            p = self.handoff / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(name)
        (self.bundle / 'annibale-rom-conversion.patch').write_text('patch')
        include = self.handoff / 'kernel-headers/include'
        for n in range(899):
            (include / f'{n}.h').touch()
        entries = []
        for part, names in [('vendor_boot', ('early.ko',)), ('system_dlkm', ('system.ko',)),
                            ('vendor_dlkm', self.audio + TOUCH_MODULES + ('mi_cam.ko', 'tfa98xx_dlkm.ko'))]:
            folder = self.handoff / 'modules' / part / 'lib/modules'
            folder.mkdir(parents=True)
            (folder / 'modules.load').write_text(''.join(name + '\n' for name in names))
            for name in names:
                (folder / name).write_text(name)
                entries.append({'partition': part, 'destination': part + '/lib/modules/' + name})
        owners = {Path(e['destination']).stem: {'partition': e['partition'], 'preloaded': True,
                                               'filename': Path(e['destination']).name} for e in entries}
        template = Path(device.__file__).with_name('annibale_native_loader.sh.in')
        self.report = {'schema_version': 1, 'status': 'handoff_prepared', 'rom_reference_commit': device.REFERENCE,
                       'flashable': False, 'release': '6.6.test', 'header_count': 901,
                       'kernel_compilation_hook': False, 'rom_built': False, 'init_boot_built': False,
                       'stage_validation_sha256': 'a' * 64, 'image_validation_sha256': 'b' * 64,
                       'loader_template_sha256': digest(template),
                       'family': 'tfa', 'module_count': len(entries)}
        scripts = self.handoff / 'native-loader'
        scripts.mkdir()
        for mode, filename in [('system', 'system_dlkm_modprobe.sh'), ('vendor', 'vendor_modprobe.sh')]:
            (scripts / filename).write_text(loader(mode, self.report['release'], ['early']))
        selected = ()
        if recovery:
            early = self.handoff / 'modules' / RAMDISK
            selected = ('early.ko',) + self.audio + (TOUCH_MODULES if touch else ())
            for name in selected:
                (early / name).write_text(name)
            load = early / 'modules.load.recovery'
            load.write_text(''.join(name + '\n' for name in selected))
            extra = self.report['recovery'] = {
                'module_count': len(selected), 'modules_load_sha256': digest(load),
                'early_init_insmods_replaced': list(RECOVERY_AUDIO), 'charger_fstab_sha256': device.CHARGER_SHA256,
                'charging_qualified': False, 'recovery_image_built': False}
            if touch:
                options = early / 'modules.options'
                options.write_text(TOUCH_OPTIONS)
                extra.update(touch=True, ramdisk_options_sha256=digest(options))
        self.inventory.return_value = owners, selected
        write_make_example(self.handoff, {'entries': entries})
        (self.handoff / 'BoardConfig.modules.mk.example').replace(self.handoff / 'Modules.mk')
        (self.handoff / 'Product.modules-loader.mk.example').unlink()
        self.record()

    def test_legacy_and_normal_only_never_replace_recovery(self):
        files, report = device.converted_inputs(self.ref)
        self.assertIsNone(report)
        self.assertNotIn(RECOVERY_RC, files)
        self.assertIn('/dev/camlog', files[UEVENTD])
        self.inventory.assert_not_called()
        self.make_bundle(recovery=False)
        files, report = device.converted_inputs(self.ref, self.handoff)
        self.assertFalse(report['recovery_module_count'])
        self.assertNotIn(RECOVERY_RC, files)
        self.assertNotIn('charger_fstab.qti', files['device.mk'])
        self.assertIn('/dev/mi_cam_sched', files[UEVENTD])
        self.assertNotIn('/dev/camlog', files[UEVENTD])

    def test_report_cannot_replace_a_device_source_file(self):
        output = self.root / 'generated'
        for destination in [self.ref / 'BoardConfig.mk', output / 'device.mk', output]:
            args = ['prepare', '--reference', str(self.ref), '--output', str(output),
                    '--report', str(destination)]
            with patch.object(sys, 'argv', args), patch.object(device, 'prepare') as prepare:
                with self.assertRaisesRegex(ValueError, 'report overlaps device source'):
                    device.main()
                prepare.assert_not_called()

    def test_recovery_uses_verified_list_and_original_charger_mount(self):
        self.make_bundle()
        files, report = device.converted_inputs(self.ref, self.handoff)
        self.assertEqual(report['recovery_module_count'], 7)
        self.assertFalse(report['recovery_touch'])
        self.assertNotIn('insmod', files[RECOVERY_RC])
        self.assertIn('mount_all /vendor/etc/charger_fstab.qti --early', files[RECOVERY_RC])
        self.assertEqual(files['device.mk'].count('/root/vendor/etc/charger_fstab.qti'), 1)
        (self.ref / CHARGER).write_text('changed')
        with self.assertRaisesRegex(ValueError, 'firmware fstab'):
            device.converted_inputs(self.ref, self.handoff)

    def test_recovery_touch_refuses_a_competing_rc_or_stale_option_digest(self):
        self.make_bundle(touch=True)
        files, report = device.converted_inputs(self.ref, self.handoff)
        self.assertTrue(report['recovery_touch'])
        self.assertNotIn(TOUCH_RC, files)
        (self.ref / TOUCH_RC).touch()
        with self.assertRaisesRegex(ValueError, 'existing recovery touch'):
            device.converted_inputs(self.ref, self.handoff)
        self.report['recovery']['ramdisk_options_sha256'] = '0' * 64
        self.record()
        with self.assertRaisesRegex(ValueError, 'metadata'):
            device.verify_handoff(self.handoff)

    def test_changed_make_fragment_and_incomplete_bundle(self):
        self.make_bundle()
        path = self.handoff / 'Modules.mk'
        path.write_text('BOARD_VENDOR_RAMDISK_KERNEL_MODULES_LOAD :=\n')
        with self.assertRaisesRegex(ValueError, 'changed handoff'):
            device.verify_handoff(self.handoff)
        self.record()
        with self.assertRaisesRegex(ValueError, 'Modules.mk'):
            device.verify_handoff(self.handoff)
        path.unlink()
        self.record()
        with self.assertRaisesRegex(ValueError, 'missing handoff'):
            device.verify_handoff(self.handoff)

    def test_mixed_normal_and_recovery_reports_fail(self):
        self.make_bundle()
        del self.report['recovery']
        self.record()
        with self.assertRaisesRegex(ValueError, 'recovery selection'):
            device.verify_handoff(self.handoff)
        with self.assertRaisesRegex(ValueError, 'output overlaps'):
            device.prepare(self.ref, self.bundle / 'out', self.handoff)

    def test_wrong_audio_family_or_kernel_release_rejected_even_with_new_manifest(self):
        self.make_bundle()
        self.report['family'] = 'sia'
        self.record()
        with self.assertRaisesRegex(ValueError, 'audio family'):
            device.verify_handoff(self.handoff)
        self.report.update(family='tfa', release='6.6.another')
        self.record()
        with self.assertRaisesRegex(ValueError, 'loader differs'):
            device.verify_handoff(self.handoff)

    def test_undeclared_header_replacement_and_incomplete_reports(self):
        self.make_bundle()
        (self.handoff / 'kernel-headers/include/asm/unistd.h').write_text('newer')
        with self.assertRaisesRegex(ValueError, 'changed handoff'):
            device.verify_handoff(self.handoff)
        self.report.pop('stage_validation_sha256')
        self.record()
        with self.assertRaisesRegex(ValueError, 'wrong handoff target'):
            device.verify_handoff(self.handoff)
