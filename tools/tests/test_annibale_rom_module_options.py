# SPDX-License-Identifier: GPL-2.0-only
"""Run the generated BoardConfig through GNU Make for both Android output layouts."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stage_annibale_android import write_make_example


OPTIONS = 'options scene_swappiness os4_foreground=1\n'
RELATIVE = 'vendor_dlkm/lib/modules/modules.options'

# Model the top-directory branch of Android core/Makefile's
# build-image-kernel-modules-dir. Nothing implicitly installs a sibling options
# file just because the corresponding .ko is in BOARD_*_KERNEL_MODULES.
MAKEFILE = r'''
include BoardConfig.modules.mk.example
.PHONY: all
all:
define install-options
all: out/$(2)/lib/modules/modules.options
out/$(2)/lib/modules/modules.options: $(1)
	@mkdir -p $$(@D)
	@awk '/^#/ {print; next} NF {if (NF < 2 || $$$$1 != "options") exit 1; $$$$1 = $$$$1; print}' $$< >$$@
endef
define image
$(if $(BOARD_$(1)_KERNEL_MODULES_OPTIONS_FILE),$(eval $(call install-options,$(BOARD_$(1)_KERNEL_MODULES_OPTIONS_FILE),$(2))))
endef
$(call image,VENDOR_RAMDISK,vendor_boot)
$(call image,SYSTEM,system_dlkm)
$(call image,VENDOR,vendor_dlkm)
'''


class RomModuleOptionsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'Makefile').write_text(MAKEFILE)

    def plan(self, os4=False, handoff=False):
        self.stage = self.root / 'modules' if handoff else self.root
        entries = []
        for part, names in (('vendor_boot', ['gcc-sun'] + ['dynamic_readahead'] * os4),
                            ('system_dlkm', ['system_base']),
                            ('vendor_dlkm', ['scene_swappiness', 'llcc-perfmon'] + ['miscore'] * os4)):
            (self.stage / part / 'lib/modules').mkdir(parents=True, exist_ok=True)
            for name in names:
                entries.append({'partition': part, 'destination': f'{part}/lib/modules/{name}.ko'})
        if os4:
            (self.stage / RELATIVE).write_text(OPTIONS)
        return {'entries': entries}

    def make(self, *arguments, error=None):
        result = subprocess.run(['make', '-s', 'all', f'ANNIBALE_MODULE_STAGE={self.stage}', *arguments],
                                cwd=self.root, capture_output=True, text=True)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)

    def test_os4_installs_exact_vendor_options_in_both_layouts(self):
        for handoff in (False, True):
            with self.subTest(handoff=handoff):
                write_make_example(self.root, self.plan(os4=True, handoff=handoff))
                self.make()
                target = self.root / 'out' / RELATIVE
                self.assertEqual(list((self.root / 'out').rglob('modules.options')), [target])
                self.assertEqual(target.read_text(), OPTIONS)
                target.unlink()

    def test_common_has_no_implicit_options_and_preserves_unrelated_owners(self):
        write_make_example(self.root, self.plan())
        self.make()
        self.assertFalse((self.root / 'out').exists())
        other = 'options other_driver enabled=1\n'
        (self.root / 'other').write_text(other)
        self.make('BOARD_VENDOR_KERNEL_MODULES_OPTIONS_FILE=other')
        self.assertEqual((self.root / 'out' / RELATIVE).read_text(), other)

    def test_common_rejects_external_os4_options_and_os4_rejects_overrides(self):
        write_make_example(self.root, self.plan())
        (self.root / 'external').write_text(OPTIONS)
        owner = 'BOARD_VENDOR_KERNEL_MODULES_OPTIONS_FILE'
        self.make(owner + '=external', error='scene_swappiness')
        write_make_example(self.root, self.plan(os4=True))
        for value in ('external', ''):
            self.make(owner + '=' + value, error=owner)
        self.make(owner + '=' + str(self.stage / RELATIVE))

    def test_blocklist_must_match_a_loaded_module_in_its_own_partition(self):
        write_make_example(self.root, self.plan(os4=True))
        blocklist = self.root / 'blocklist'
        blocklist.write_text('# blocklist llcc_perfmon\n\nblocklist llcc_perfmon_test\n')
        self.make('BOARD_VENDOR_KERNEL_MODULES_BLOCKLIST_FILE=blocklist')
        for prefix, name in (('VENDOR', 'llcc_perfmon'), ('SYSTEM', 'system-base.ko'),
                             ('VENDOR_RAMDISK', 'gcc_sun')):
            blocklist.write_text(f'blocklist\t  {name}\n')
            self.make(f'BOARD_{prefix}_KERNEL_MODULES_BLOCKLIST_FILE=blocklist',
                      error=name.removesuffix('.ko').replace('-', '_'))
        blocklist.write_text('blocklist llcc_perfmon\n')
        self.make('BOARD_VENDOR_RAMDISK_KERNEL_MODULES_BLOCKLIST_FILE=blocklist')
        self.make('BOARD_VENDOR_KERNEL_MODULES_BLOCKLIST_FILE=missing', error='!unreadable')

    def test_existing_archives_are_also_module_owners(self):
        write_make_example(self.root, self.plan())
        for prefix in ('VENDOR', 'SYSTEM', 'VENDOR_RAMDISK'):
            self.make(f'BOARD_{prefix}_KERNEL_MODULES_ARCHIVE=stock.zip', error='module owner')

    def test_staged_options_must_match_the_selected_profile_and_partition(self):
        plan = self.plan(os4=True, handoff=True)
        path = self.stage / RELATIVE
        path.unlink()
        for value in (None, '', OPTIONS.replace('=1', '=0'), OPTIONS + OPTIONS):
            if value is not None:
                path.write_text(value)
            with self.assertRaisesRegex(ValueError, 'modules.options'):
                write_make_example(self.root, plan)
        path.write_text(OPTIONS)
        with self.assertRaisesRegex(ValueError, 'modules.options'):
            write_make_example(self.root, self.plan(handoff=True))
        path.rename(self.stage / 'system_dlkm/lib/modules/modules.options')
        with self.assertRaisesRegex(ValueError, 'system_dlkm'):
            write_make_example(self.root, plan)


if __name__ == '__main__':
    unittest.main()
