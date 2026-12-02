# SPDX-License-Identifier: GPL-2.0-only
"""Check final Annibale boot selectors and missing first-stage module inputs."""
import hashlib
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_native_dt import DTBO_PARTITION_SIZE, read_profile
from build_annibale_native_images import verify_early_files, verify_native_header


class VendorBootTests(unittest.TestCase):
    def test_unselected_or_shifted_vendor_ramdisk_is_rejected(self):
        stock, image = bytearray(12288), bytearray(8192)
        layout = {'cmdline': 'bootconfig', 'entries': [
            {'name': '', 'type': 1, 'offset': 0, 'size': 4, 'board_id': [0] * 16},
            {'name': 'dlkm', 'type': 3, 'offset': 4, 'size': 11, 'board_id': [0] * 16}]}
        verify_native_header(stock, image, layout, 'bootconfig', 4, 11)
        entry = layout['entries'][1]
        for key, bad in [('board_id', [42] + [0] * 15), ('name', 'recovery'), ('offset', 0)]:
            with self.subTest(key=key):
                original = entry[key]
                entry[key] = bad
                with self.assertRaises(ValueError):
                    verify_native_header(stock, image, layout, 'bootconfig', 4, 11)
                entry[key] = original
        image[2104] = 1
        with self.assertRaisesRegex(ValueError, 'load address'):
            verify_native_header(stock, image, layout, 'bootconfig', 4, 11)

    def test_archive_missing_early_module_fails_even_with_its_valid_load_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'lib/modules'
            folder.mkdir(parents=True)
            entries = {}
            for name, data in [('modules.load', b'foo.ko\n'), ('foo.ko', b'module')]:
                (folder / name).write_bytes(data)
                entries['lib/modules/' + name] = {'data': data, 'mode': stat.S_IFREG | 0o644}
            verify_early_files(entries, root)
            del entries['lib/modules/foo.ko']
            with self.assertRaisesRegex(ValueError, 'file set'):
                verify_early_files(entries, root)


def words(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def root_fdt(properties):
    # Standard FDT header, empty reservation terminator and root-only structure.
    strings, structure = bytearray(), bytearray(words(1, 0))
    for name, value in properties.items():
        structure.extend(words(3, len(value), len(strings)) + value)
        strings.extend(name.encode() + b'\0')
    structure.extend(words(2, 9))
    total = 56 + len(structure) + len(strings)
    return words(0xd00dfeed, total, 56, 56 + len(structure), 40, 17, 16, 0,
                 len(strings), len(structure)) + bytes(16) + structure + strings


class DtHandoffTests(unittest.TestCase):
    def test_readback_uses_image_selectors_and_checks_partition_size(self):
        # The DT job supplies the paired source tree through PYTHONPATH.
        try:
            from build_annibale_dt_images import BASES, SOCS
        except ModuleNotFoundError as exc:
            if exc.name != 'build_annibale_dt_images':
                raise
            self.skipTest('requires paired devicetree tools')
        family, mode = 'sia', 'native'
        dtb = b''.join(root_fdt({'qcom,msm-id': words(*pair)}) for pair in BASES.values())
        overlays = [root_fdt({'qcom,msm-id': b''.join(words(soc, revision) for soc in SOCS),
                              'qcom,board-id': words(0x40008, 0), 'xiaomi,miboard-id': words(0xb, 0)})
                    for revision in (0x10000, 0x20000)]
        size = 96 + sum(map(len, overlays))
        dtbo = (words(0xd7b7ab1e, size, 32, 32, 2, 32, 4096, 0) +
                words(len(overlays[0]), 96, 0, 0, 0, 0, 0, 0) +
                words(len(overlays[1]), 96 + len(overlays[0]), 0, 0, 0, 0, 0, 0) +
                b''.join(overlays))
        selection = {name: int(rev == 0x20000) for name, (_, rev) in BASES.items()}
        report = {'status': 'passed', 'base_order': list(BASES),
                  'dtb_sha256': hashlib.sha256(dtb).hexdigest(),
                  'profiles': {'sia-native': {'entries': 2, 'selection': selection,
                                              'dtbo_sha256': hashlib.sha256(dtbo).hexdigest()}},
                  'compositions': [{'base': name, 'family': family, 'display_mode': mode,
                                    'entry': index, 'sha256': 'merged'} for name, index in selection.items()]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'sia-native').mkdir()
            (root / 'dtb.img').write_bytes(dtb)
            image = root / 'sia-native/dtbo.img'
            image.write_bytes(dtbo)
            self.assertEqual(read_profile(root, report, family, mode)[:2], (dtb, dtbo))
            row = report['compositions'][0]
            row['entry'] ^= 1
            with self.assertRaisesRegex(ValueError, 'wrong overlay'):
                read_profile(root, report, family, mode)
            row['entry'] ^= 1
            with image.open('ab') as stream:
                stream.truncate(DTBO_PARTITION_SIZE + 1)
            with self.assertRaisesRegex(ValueError, 'partition'):
                read_profile(root, report, family, mode)
