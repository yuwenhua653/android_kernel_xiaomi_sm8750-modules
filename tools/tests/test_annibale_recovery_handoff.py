# SPDX-License-Identifier: GPL-2.0-only
"""Verify the separate first_stage_init lists and the pinned recovery rc conversion."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_recovery_handoff import (CHARGER_MODULE, NO_BUCK_OPTIONS, RAMDISK, RECOVERY_AUDIO,
                                       RECOVERY_RC, TOUCH_MODULES, recovery_options,
                                       TOUCH_OPTIONS, TOUCH_RC, convert_recovery, recovery_modules)
from stage_annibale_android import write_make_example


class RecoveryMakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.stage = self.out / 'modules'
        self.root = self.stage / RAMDISK
        self.entries = []
        for part, name in [('vendor_boot', 'gcc-sun'), ('system_dlkm', 'system_base'),
                           ('vendor_dlkm', 'repeater'), ('vendor_dlkm', 'dwc3-msm'), ('vendor_dlkm', 'late')]:
            dest = f'{part}/lib/modules/{name}.ko'
            self.entries.append({'partition': part, 'destination': dest})
            path = self.stage / dest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
            if part == 'vendor_dlkm' and name != 'late':
                (self.root / path.name).write_text(name)
        (self.root / 'modules.load').write_text('gcc-sun.ko\n')
        self.recovery = 'gcc-sun.ko\nrepeater.ko\ndwc3-msm.ko\n'
        (self.root / 'modules.load.recovery').write_text(self.recovery)
        # android_build@90d0063 core/Makefile: use basename, retain order.
        (self.out / 'Makefile').write_text('''include BoardConfig.modules.mk.example
all:
	@echo $(BOARD_VENDOR_RAMDISK_KERNEL_MODULES)
	@echo $(notdir $(BOARD_VENDOR_RAMDISK_KERNEL_MODULES_LOAD))
	@echo $(notdir $(BOARD_VENDOR_RAMDISK_RECOVERY_KERNEL_MODULES_LOAD))
	@echo $(notdir $(BOARD_VENDOR_KERNEL_MODULES_LOAD))
	@echo $(notdir $(BOARD_SYSTEM_KERNEL_MODULES_LOAD))
''')

    def generate(self):
        write_make_example(self.out, {'entries': self.entries})

    def make(self, *args):
        return subprocess.run(['make', '-s', 'ANNIBALE_MODULE_STAGE=modules', *args],
                              cwd=self.out, capture_output=True, text=True)

    def test_ramdisk_union_does_not_expand_normal_or_shrink_late_loads(self):
        self.generate()
        run = self.make()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.splitlines(), [
            ' '.join(f'modules/{RAMDISK}/{name}' for name in self.recovery.splitlines()),
            'gcc-sun.ko', ' '.join(self.recovery.splitlines()), 'repeater.ko dwc3-msm.ko late.ko', 'system_base.ko'])
        for child in self.stage.iterdir():
            child.rename(self.out / child.name)
        self.stage.rmdir()
        self.generate()
        self.assertEqual(self.make().stdout, run.stdout)

    def test_build_only_module_rejected_in_both_handoffs_and_charger_lists(self):
        for recovery in (True, False):
            if not recovery:
                (self.root / 'modules.load.recovery').unlink()
            self.generate()
            for prefix in ('VENDOR_RAMDISK', 'VENDOR_KERNEL_RAMDISK'):
                owner = 'BOARD_' + prefix + '_CHARGER_KERNEL_MODULES_LOAD='
                self.assertEqual(self.make(owner + 'dir/gcc-sun.ko').returncode, 0)
                for name in ('dir/mitee_dlkm.ko', 'mitee-dlkm', 'mitee-dlkm.ko', 'mitee_dlkm'):
                    run = self.make(owner + 'gcc-sun.ko ' + name)
                    self.assertNotEqual(run.returncode, 0)
                    self.assertIn('build-only mitee_dlkm', run.stderr)
            for part in ('vendor_boot', 'vendor_dlkm', 'system_dlkm'):
                dest = f'{part}/lib/modules/mitee-dlkm.ko'
                self.entries.append({'partition': part, 'destination': dest})
                with self.assertRaisesRegex(ValueError, 'mitee_dlkm is build-only'):
                    self.generate()
                self.entries.pop()

    def add_touch(self):
        for name in TOUCH_MODULES:
            rel = 'vendor_dlkm/lib/modules/' + name
            self.entries.append({'partition': 'vendor_dlkm', 'destination': rel})
            (self.stage / rel).write_text(name)
            (self.root / name).write_text(name)
        (self.root / 'modules.load.recovery').write_text(self.recovery + ''.join(n + '\n' for n in TOUCH_MODULES))
        (self.root / 'modules.options').write_text(TOUCH_OPTIONS)

    @patch('annibale_recovery_handoff.module_info')
    def test_reviewed_early_option_has_one_owner_and_no_late_copy(self, info):
        self.add_touch()
        info.return_value = ({'name': ['goodix_core'], 'parmtype': ['recovery_coords:bool']}, {})
        self.generate()
        self.assertEqual(info.call_args.args[0], self.root / 'goodix_core.ko')
        with (self.out / 'Makefile').open('a') as out:
            out.write('\t@echo "$(BOARD_VENDOR_RAMDISK_KERNEL_MODULES_OPTIONS_FILE)"\n'
                      '\t@echo "vendor=$(BOARD_VENDOR_KERNEL_MODULES_OPTIONS_FILE)"\n')
        run = self.make()
        self.assertEqual(run.returncode, 0, run.stderr)
        lines = run.stdout.splitlines()
        self.assertNotIn('goodix_core', lines[1])
        self.assertIn('goodix_core.ko', lines[2])
        self.assertEqual(lines[-2:], ['modules/vendor_boot/lib/modules/modules.options', 'vendor='])
        for value in ('', 'other'):
            self.assertNotEqual(self.make('BOARD_VENDOR_RAMDISK_KERNEL_MODULES_OPTIONS_FILE=' + value).returncode, 0)
        for value in ('options goodix-core recovery_coords=1',
                      'options /vendor/lib/modules/goodix_core.ko recovery_coords=1',
                      'dyn_options /vendor/lib/modules/goodix-core.ko root unused'):
            (self.out / 'other').write_text(value + '\n')
            run = self.make('BOARD_VENDOR_KERNEL_MODULES_OPTIONS_FILE=other')
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('goodix_core', run.stderr)

    @patch('annibale_recovery_handoff.module_info')
    def test_touch_options_are_not_shared_with_charger_modules(self, info):
        self.add_touch()
        info.return_value = ({'name': ['goodix_core'], 'parmtype': ['recovery_coords:bool']}, {})
        self.generate()
        for prefix in ('VENDOR_RAMDISK', 'VENDOR_KERNEL_RAMDISK'):
            owner = 'BOARD_' + prefix + '_CHARGER_KERNEL_MODULES_LOAD='
            self.assertEqual(self.make(owner + 'dir/gcc-sun.ko').returncode, 0)
            for extra in ('goodix-core', 'dir/goodix_core.ko', 'xiaomi_touch.ko', 'unknown.ko'):
                result = self.make(owner + 'gcc-sun.ko ' + extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Charger list', result.stderr)

    @patch('annibale_recovery_handoff.module_info')
    def test_rejects_old_modules_or_leaked_parameter(self, info):
        self.add_touch()
        for types in ([], ['recovery_coords:int'], ['recovery_coords:bool'] * 2):
            info.return_value = ({'name': ['goodix_core'], 'parmtype': types}, {})
            with self.assertRaisesRegex(ValueError, 'coordinate parameter'):
                self.generate()
        info.return_value = ({'name': ['goodix_core'], 'parmtype': ['recovery_coords:bool']}, {})
        for part in ('system_dlkm', 'vendor_dlkm'):
            late = self.stage / part / 'lib/modules/modules.options'
            for name in ('goodix-core.ko', '/vendor/lib/modules/goodix-core.ko', 'goodix_core'):
                late.write_text(f'options {name} recovery_coords=1\n')
                with self.assertRaisesRegex(ValueError, 'normal loading'):
                    self.generate()
            late.unlink()
        options = self.root / 'modules.options'
        for data in ('', TOUCH_OPTIONS * 2, 'options goodix_core recovery_coords=0\n'):
            options.write_text(data)
            with self.assertRaisesRegex(ValueError, 'recovery touch options'):
                self.generate()
        options.unlink()
        with self.assertRaisesRegex(ValueError, 'recovery touch options'):
            self.generate()

    @patch('annibale_recovery_handoff.module_info')
    def test_charger_only_option_stays_in_recovery(self, info):
        name = CHARGER_MODULE + '.ko'
        rel = 'vendor_dlkm/lib/modules/' + name
        self.entries.append({'partition': 'vendor_dlkm', 'destination': rel})
        (self.stage / rel).write_text(name)
        (self.root / name).write_text(name)
        (self.root / 'modules.load.recovery').write_text(self.recovery + name + '\n')
        options = self.root / 'modules.options'
        info.return_value = ({'name': [CHARGER_MODULE], 'parmtype': ['recovery_no_buck:bool']}, {})
        for raw in (None, NO_BUCK_OPTIONS * 2, TOUCH_OPTIONS, NO_BUCK_OPTIONS.replace('=1', '=0')):
            if raw:
                options.write_text(raw)
            with self.assertRaisesRegex(ValueError, 'MCA options'):
                self.generate()
        options.write_text(NO_BUCK_OPTIONS)
        self.generate()
        with (self.out / 'Makefile').open('a') as out:
            out.write('\t@echo "$(BOARD_VENDOR_RAMDISK_KERNEL_MODULES_OPTIONS_FILE)"\n')
        run = self.make()
        self.assertEqual(run.returncode, 0, run.stderr)
        lines = run.stdout.splitlines()
        self.assertNotIn(name, lines[1])
        self.assertIn(name, lines[2])
        self.assertIn(name, lines[3])
        self.assertEqual(lines[-1], 'modules/vendor_boot/lib/modules/modules.options')
        for prefix in ('VENDOR_RAMDISK', 'VENDOR_KERNEL_RAMDISK'):
            self.assertNotEqual(self.make('BOARD_' + prefix + '_CHARGER_KERNEL_MODULES_LOAD=' + name).returncode, 0)
        for part in ('vendor_dlkm', 'system_dlkm'):
            late = self.stage / part / 'lib/modules/modules.options'
            for value in (NO_BUCK_OPTIONS, 'options mca-business-charger-comp recovery-no-buck=1',
                          'options mca_business_charger_comp "recovery_no_buck=1"',
                          'options mca-business-charger-comp "recovery-no-buck=1"',
                          'dyn_options /vendor/lib/modules/' + name + ' root unused'):
                late.write_text(value)
                with self.assertRaisesRegex(ValueError, 'MCA recovery options'):
                    self.generate()
            late.unlink()
        with self.assertRaisesRegex(ValueError, 'conflicts with buck'):
            recovery_options(self.stage, (name, 'mca-strategy-buckchg.ko'))
        with self.assertRaisesRegex(ValueError, 'charger filename'):
            recovery_options(self.stage, (name.replace('_', '-'),))
        for params in (['recovery_no_buck:bool'] * 2, ['recovery_no_buck:int']):
            info.return_value = ({'name': [CHARGER_MODULE], 'parmtype': params}, {})
            with self.assertRaisesRegex(ValueError, 'invalid recovery_no_buck'):
                self.generate()
        info.return_value = ({'name': ['wrong']}, {})
        with self.assertRaisesRegex(ValueError, 'wrong recovery charger'):
            self.generate()
        self.entries[-1].update(partition='vendor_boot', destination=RAMDISK + '/' + name)
        (self.root / 'modules.load').write_text('gcc-sun.ko\n' + name + '\n')
        (self.root / 'modules.load.recovery').write_text('gcc-sun.ko\n' + name + '\nrepeater.ko\n')
        with self.assertRaisesRegex(ValueError, 'normal first-stage'):
            self.generate()

    def test_no_options_for_plain_recovery(self):
        (self.root / 'modules.options').write_text(TOUCH_OPTIONS)
        with self.assertRaisesRegex(ValueError, 'unexpected ramdisk options'):
            self.generate()

    def test_rejects_duplicate_owners_and_external_recovery_only_policy(self):
        self.generate()
        for arg in ('BOARD_VENDOR_RAMDISK_RECOVERY_KERNEL_MODULES_LOAD=stock.ko',
                    'BOARD_VENDOR_RAMDISK_RECOVERY_KERNEL_MODULES_LOAD=',
                    'BOARD_VENDOR_RAMDISK_KERNEL_MODULES_LOAD=',
                    'BOARD_RECOVERY_KERNEL_MODULES=stock.ko',
                    'BOARD_RECOVERY_KERNEL_MODULES_ARCHIVE=stock.zip'):
            with self.subTest(arg=arg):
                self.assertNotEqual(self.make(arg).returncode, 0)
        for kind in ('blocklist', 'options'):
            (self.out / kind).write_text(f'{kind} dwc3_msm\n')
            run = self.make(f'BOARD_VENDOR_RAMDISK_KERNEL_MODULES_{kind.upper()}_FILE={kind}')
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('dwc3_msm', run.stderr)

    def test_rejects_missing_duplicate_and_unowned_modules(self):
        for text in ('', 'gcc-sun.ko\n', self.recovery.replace('gcc-sun.ko\n', ''),
                     self.recovery + 'repeater.ko\n', self.recovery + 'foreign.ko\n',
                     self.recovery + '../bad.ko\n', self.recovery.replace('dwc3-msm', 'dwc3_msm')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                (self.root / 'modules.load.recovery').write_text(text)
                self.generate()

    def test_full_normal_list_must_come_first_in_both_lists(self):
        (self.root / 'modules.load.recovery').write_text('repeater.ko\ngcc-sun.ko\ndwc3-msm.ko\n')
        with self.assertRaisesRegex(ValueError, 'normal load order'):
            self.generate()

    def test_rejects_even_an_identical_copy_from_system_dlkm(self):
        (self.root / 'system_base.ko').write_text('system_base')
        (self.root / 'modules.load.recovery').write_text(self.recovery + 'system_base.ko\n')
        with self.assertRaisesRegex(ValueError, 'vendor_dlkm'):
            self.generate()

    def test_rom_handoff_binds_recovery_list_to_validation(self):
        report = {'module_count': 3, 'touch': False,
                  'modules_load_sha256': hashlib.sha256(self.recovery.encode()).hexdigest()}
        validation = {'recovery': report}
        self.assertEqual(recovery_modules(self.stage, self.entries, validation=validation),
                         tuple(self.recovery.splitlines()))
        for bad in (None, dict(report, module_count=2), dict(report, modules_load_sha256='0' * 64)):
            with self.assertRaisesRegex(ValueError, 'stage validation'):
                recovery_modules(self.stage, self.entries, validation={'recovery': bad} if bad else {})
        with self.assertRaisesRegex(ValueError, 'touch flag'):
            recovery_modules(self.stage, self.entries, validation={'recovery': dict(report, touch=True)})
        (self.root / 'modules.load.recovery').unlink()
        with self.assertRaisesRegex(ValueError, 'list missing'):
            recovery_modules(self.stage, self.entries, validation=validation)

    @patch('annibale_recovery_handoff.module_info')
    def test_touch_list_requires_explicit_selection_and_both_vendor_modules(self, info):
        info.return_value = ({'name': ['goodix_core'], 'parmtype': ['recovery_coords:bool']}, {})
        (self.root / 'modules.options').write_text(TOUCH_OPTIONS)
        for name in TOUCH_MODULES:
            dest = f'vendor_dlkm/lib/modules/{name}'
            self.entries.append({'partition': 'vendor_dlkm', 'destination': dest})
            (self.stage / dest).write_text(name)
            (self.root / name).write_text(name)
            self.recovery += name + '\n'
            (self.root / 'modules.load.recovery').write_text(self.recovery)
            if name == TOUCH_MODULES[0]:
                with self.assertRaisesRegex(ValueError, 'touch modules'):
                    self.generate()
        report = {'module_count': 5, 'modules_load_sha256': hashlib.sha256(self.recovery.encode()).hexdigest()}
        for value in (False, 1, None):
            with self.assertRaisesRegex(ValueError, 'touch flag'):
                recovery_modules(self.stage, self.entries, validation={'recovery': dict(report, touch=value)})
        names = recovery_modules(self.stage, self.entries, validation={'recovery': dict(report, touch=True)})
        self.assertEqual(names[-2:], TOUCH_MODULES)

    def test_rejects_missing_copy_wrong_bytes_and_symlinks(self):
        path = self.root / 'dwc3-msm.ko'
        path.write_text('stock')
        with self.assertRaisesRegex(ValueError, 'different recovery'):
            self.generate()
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'file set'):
            self.generate()
        path.symlink_to(self.stage / 'vendor_dlkm/lib/modules/dwc3-msm.ko')
        with self.assertRaisesRegex(ValueError, 'linked recovery'):
            self.generate()


class RecoveryInitTests(unittest.TestCase):
    def setUp(self):
        self.names = [name + '.ko' for name in RECOVERY_AUDIO]
        self.tail = ('on init\n    setprop sys.usb.configfs 1\n\non fs\n'
                     '    mount_all /vendor/etc/charger_fstab.qti --early\n')
        self.files = {'device.mk': 'PRODUCT_PACKAGES += init.recovery.qcom.rc charger_fw_fstab.qti\n',
                      RECOVERY_RC: 'on early-init\n' + ''.join(
                          f'    insmod /vendor/lib/modules/{name}\n' for name in self.names) + '\n' + self.tail}

    def test_removes_only_replaced_insmods_and_supplies_recovery_fstab(self):
        convert_recovery(self.files, self.names)
        self.assertNotIn('insmod ', self.files[RECOVERY_RC])
        self.assertTrue(self.files[RECOVERY_RC].endswith(self.tail))
        self.assertNotIn(TOUCH_RC, self.files)
        self.assertNotIn('enable_touch_raw', self.files[RECOVERY_RC])
        self.assertIn('$(LOCAL_PATH)/rootdir/etc/charger_fw_fstab.qti:'
                      '$(TARGET_COPY_OUT_RECOVERY)/root/vendor/etc/charger_fstab.qti', self.files['device.mk'])

    def test_no_second_coordinate_owner_in_recovery_init(self):
        convert_recovery(self.files, self.names + list(TOUCH_MODULES))
        self.assertNotIn('enable_touch_raw', self.files[RECOVERY_RC])
        self.assertNotIn(TOUCH_RC, self.files)
        self.assertNotIn(Path(TOUCH_RC).name, self.files['device.mk'])
        self.assertNotIn('$(TARGET_COPY_OUT_VENDOR)/', self.files['device.mk'])

    def test_rejects_partial_touch_or_existing_coordinate_owner(self):
        for extra in (TOUCH_MODULES[:1], TOUCH_MODULES[1:], TOUCH_MODULES[::-1]):
            with self.assertRaisesRegex(ValueError, 'touch modules'):
                convert_recovery(self.files.copy(), self.names + list(extra))
        for path in ('/sys/devices/virtual/touch/touch_dev/enable_touch_raw', '/sys/class/touch/touch_dev/enable_touch_raw'):
            files = self.files.copy()
            files[RECOVERY_RC] += f'    write {path} 1\n'
            with self.assertRaisesRegex(ValueError, 'existing recovery touch'):
                convert_recovery(files, self.names + list(TOUCH_MODULES))
        for key in (TOUCH_RC, 'device.mk'):
            files = self.files.copy()
            files[key] = files.get(key, '') + '# ' + Path(TOUCH_RC).name + '\n'
            with self.assertRaisesRegex(ValueError, 'existing recovery touch'):
                convert_recovery(files, self.names + list(TOUCH_MODULES))

    def test_rejects_missing_provider_changed_action_and_existing_copy(self):
        with self.assertRaisesRegex(ValueError, 'audio provider'):
            convert_recovery(self.files.copy(), self.names[:-1])
        for key, before, after in ((RECOVERY_RC, 'on init', '    write /other 1\non init'),
                                   (RECOVERY_RC, '--early', '--late'),
                                   ('device.mk', 'charger_fw_fstab.qti', 'charger_fstab.qti')):
            files = self.files.copy()
            files[key] = files[key].replace(before, after)
            with self.assertRaises(ValueError):
                convert_recovery(files, self.names)


if __name__ == '__main__':
    unittest.main()
