# SPDX-License-Identifier: GPL-2.0-only
"""Audit normal init owners when first-stage recovery shares their binaries."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_recovery_handoff import TOUCH_OPTIONS
from check_annibale_vendor_runtime import check_module_actions, handoff_inventory, module_inventory


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bundle = Path(temp.name)
        self.early, self.system, self.vendor = [
            self.bundle / 'modules' / part / 'lib/modules'
            for part in ('vendor_boot', 'system_dlkm', 'vendor_dlkm')]
        for directory, names in [(self.early, ['z-start', 'early']),
                                 (self.system, ['system_only']),
                                 (self.vendor, ['audio', 'xiaomi_touch', 'goodix_core'])]:
            directory.mkdir(parents=True)
            (directory / 'modules.load').write_text(''.join(n + '.ko\n' for n in names))
            for name in names:
                (directory / (name + '.ko')).write_text(name)
        (self.vendor / 'optional.ko').write_text('optional')

        def info(path):
            return {'name': [path.stem.replace('-', '_')], 'parmtype': ['recovery_coords:bool'],
                    'vermagic': ['6.6.test SMP'], 'depends': ['']}, {'module_layout': 42}

        self.info = self.enterContext(patch('check_annibale_vendor_runtime.module_info', side_effect=info))
        self.enterContext(patch('annibale_recovery_handoff.module_info', side_effect=info))
        self.enterContext(patch('check_annibale_vendor_runtime.module_parameters', return_value={}))

    def add_recovery(self, touch=False):
        copies = ['audio.ko']
        if touch:
            copies += ['xiaomi_touch.ko', 'goodix_core.ko']
            (self.early / 'modules.options').write_text(TOUCH_OPTIONS)
        for name in copies:
            (self.early / name).write_bytes((self.vendor / name).read_bytes())
        names = ['z-start.ko', 'early.ko'] + copies
        (self.early / 'modules.load.recovery').write_text(''.join(n + '\n' for n in names))
        (self.early / 'modules.dep').write_text(''.join('/lib/modules/' + n + ':\n' for n in names))
        (self.early / 'modules.softdep').write_text('')
        return tuple(names)

    def test_unowned_charger_file_cannot_use_recovery_copies(self):
        self.add_recovery(True)
        charger = self.early / 'modules.load.charger'
        for value in ('goodix_core.ko', 'mca_business_charger_comp.ko', 'early.ko'):
            charger.write_text(value + '\n')
            with self.assertRaisesRegex(ValueError, 'unowned charger'):
                handoff_inventory(self.bundle)
            charger.unlink()
        for target in ('modules.load.recovery', 'absent'):
            charger.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'unowned charger'):
                handoff_inventory(self.bundle)
            charger.unlink()

    def test_recovery_does_not_change_normal_owners(self):
        normal, names = handoff_inventory(self.bundle)
        self.assertEqual(names, ())
        self.assertFalse(normal['optional']['preloaded'])
        self.assertEqual(normal['audio']['partition'], 'vendor_dlkm')
        for touch in (False, True):
            names = self.add_recovery(touch)
            self.assertEqual(handoff_inventory(self.bundle), (normal, names))
            actions = check_module_actions({'init.rc': 'on boot\n    insmod /lib/modules/audio.ko\n'},
                                           module_inventory(self.bundle))
            self.assertEqual(actions['issues'][0]['kind'], 'module_partition_mismatch')

    def test_unowned_duplicate_still_fails(self):
        (self.early / 'audio.ko').write_text('audio')
        with self.assertRaisesRegex(ValueError, 'duplicate handoff'):
            module_inventory(self.bundle)
        self.add_recovery()
        (self.system / 'audio.ko').write_text('audio')
        with self.assertRaisesRegex(ValueError, 'duplicate handoff'):
            module_inventory(self.bundle)

    def test_wrong_bytes_or_system_copy_rejected(self):
        self.add_recovery()
        (self.early / 'audio.ko').write_text('wrong build')
        with self.assertRaisesRegex(ValueError, 'different recovery module'):
            module_inventory(self.bundle)
        (self.early / 'audio.ko').rename(self.early / 'system_only.ko')
        (self.early / 'modules.load.recovery').write_text('z-start.ko\nearly.ko\nsystem_only.ko\n')
        with self.assertRaisesRegex(ValueError, 'vendor_dlkm'):
            module_inventory(self.bundle)

    def test_duplicate_or_missing_normal_entries(self):
        for load in ('early.ko\nearly.ko\n', 'absent.ko\n', '../early.ko\n', ''):
            (self.early / 'modules.load').write_text(load)
            with self.assertRaisesRegex(ValueError, 'normal module list'):
                handoff_inventory(self.bundle)

    def test_elf_name_mismatch(self):
        self.info.side_effect = lambda p: ({'name': ['another']}, {})
        with self.assertRaisesRegex(ValueError, 'ELF name mismatch'):
            handoff_inventory(self.bundle)

    def test_reject_mixed_release_flags_crc_and_missing_dependency(self):
        self.add_recovery(True)
        with self.assertRaisesRegex(ValueError, 'kernel release'):
            handoff_inventory(self.bundle, expected_release='6.6.other')
        original = self.info.side_effect
        for fault, reason in [('flags', 'mixed handoff vermagic'), ('crc', 'CRC differs'),
                              ('depends', 'unresolved handoff dependency')]:
            def changed(path):
                info, imports = original(path)
                if path.stem == 'audio':
                    if fault == 'flags':
                        info['vermagic'] = ['6.6.test SMP preempt']
                    elif fault == 'crc':
                        imports['module_layout'] += 1
                    else:
                        info['depends'] = ['not_packaged']
                return info, imports

            self.info.side_effect = changed
            with self.subTest(fault=fault), self.assertRaisesRegex(ValueError, reason):
                handoff_inventory(self.bundle, expected_release='6.6.test')

    def test_recovery_must_not_pull_extra_normal_dependencies(self):
        self.add_recovery()
        (self.early / 'modules.softdep').write_text('softdep early post: audio\n')
        with self.assertRaisesRegex(ValueError, 'soft dependency'):
            handoff_inventory(self.bundle)
        (self.early / 'modules.softdep').unlink()
        with self.assertRaisesRegex(ValueError, 'recovery index'):
            handoff_inventory(self.bundle)

    def test_recovery_indexes_must_cover_elf_dependencies(self):
        self.add_recovery(True)
        original = self.info.side_effect

        def goodix(path):
            info, imports = original(path)
            if path.stem == 'goodix_core':
                info.update(depends=['xiaomi_touch'], softdep=['pre: audio'])
            return info, imports

        self.info.side_effect = goodix
        with self.assertRaisesRegex(ValueError, 'missing hard dependency|soft dependency index'):
            handoff_inventory(self.bundle)
        deps = self.early / 'modules.dep'
        deps.write_text(deps.read_text().replace('goodix_core.ko:', 'goodix_core.ko: /lib/modules/xiaomi_touch.ko'))
        with self.assertRaisesRegex(ValueError, 'soft dependency index'):
            handoff_inventory(self.bundle)
        (self.early / 'modules.softdep').write_text('softdep goodix_core pre: audio\n')
        self.assertIn('goodix_core.ko', handoff_inventory(self.bundle)[1])

    def test_recovery_vendor_copy_must_have_normal_load_owner(self):
        self.add_recovery()
        (self.vendor / 'modules.load').write_text('goodix_core.ko\n')
        with self.assertRaisesRegex(ValueError, 'normal load owner'):
            handoff_inventory(self.bundle)

    def test_recovery_option_cannot_leak_into_late_init(self):
        self.add_recovery(True)
        inventory = module_inventory(self.bundle)
        inventory['goodix_core']['parameters'] = ['recovery_coords']
        inventory['mca_business_charger_comp'] = dict(inventory['goodix_core'], parameters=['recovery_no_buck'])
        for cmd in ('insmod /vendor/lib/modules/mca_business_charger_comp.ko recovery_no_buck=1',
                    'modprobe -d /vendor/lib/modules mca-business-charger-comp recovery-no-buck=1',
                    'insmod /vendor/lib/modules/goodix_core.ko recovery_coords=1',
                    'modprobe -d /vendor/lib/modules goodix-core recovery-coords=1'):
            actions = check_module_actions({'boot.rc': 'on boot\n    ' + cmd + '\n'}, inventory)
            self.assertEqual(actions['issues'][0]['kind'], 'recovery_option_outside_first_stage')
        (self.vendor / 'modules.options').write_text(TOUCH_OPTIONS)
        with self.assertRaisesRegex(ValueError, 'normal loading'):
            module_inventory(self.bundle)
