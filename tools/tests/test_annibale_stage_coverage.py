# SPDX-License-Identifier: GPL-2.0-only
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit_annibale_oss_stage as coverage


class StageCoverageTests(unittest.TestCase):
    def test_four_disjoint_states_and_non_reference(self):
        wanted = {'vendor_boot': {'a', 'b'}, 'vendor_dlkm': {'c', 'd'}}
        installed = {'a': 'vendor_boot', 'b': 'vendor_dlkm', 'e': 'system_dlkm'}
        row = coverage.compare(wanted, set('abce'), installed)
        self.assertEqual(row['same_name_built'], 3)
        self.assertEqual(row['same_name_staged'], 2)
        self.assertEqual(row['same_partition'], ['a'])
        self.assertEqual(row['moved'], [{'name': 'b', 'stage': 'vendor_dlkm', 'reference': 'vendor_boot'}])
        self.assertEqual(row['built_not_staged'], ['c'])
        self.assertEqual(row['no_same_name_build'], ['d'])
        self.assertEqual(row['outside_vendor_reference'], ['e'])

    def test_reject_conflicts_and_unverified_installations(self):
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            coverage.compare({'vendor_boot': {'a'}, 'vendor_dlkm': {'a'}}, set(), {})
        for built, name in [(set(), 'x'), ({'cpq'}, 'cpq'), ({'io_monitor'}, 'io_monitor'),
                            ({'dump_binder'}, 'dump_binder')]:
            with self.assertRaisesRegex(ValueError, 'unbuilt or review-only'):
                coverage.compare({}, built, {name: 'vendor_boot'})

    def test_load_list_source_hash_and_staged_identity(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            entries, records = [], []
            for i, part in enumerate(coverage.PARTITIONS):
                directory = root / part / 'lib/modules'
                directory.mkdir(parents=True)
                names = []
                for name in ('provider' + str(i), 'consumer' + str(i)):
                    dst = directory / (name + '.ko')
                    dst.write_text(name)
                    names.append(dst.name)
                    rel = str(dst.relative_to(root))
                    entries.append(dict(name=name, destination=rel, partition=part, sha256='src'))
                    records.append(dict(name=name, destination=rel, installed_sha256=coverage.digest(dst),
                                        source_sha256='src'))
                (directory / 'modules.load').write_text(''.join(n + '\n' for n in names))

            def run(rows=records, magic='release'):
                def elf(path):
                    return {'vermagic': ['release'], 'name': [path.stem]}, {}
                with patch.object(coverage, 'module_info', elf):
                    return coverage.verify_files(root, {'selected_module_count': 6, 'modules': rows},
                                                 {'entries': entries}, magic)
            self.assertEqual(len(run()), 6)
            with self.assertRaisesRegex(ValueError, 'ELF identity'):
                run(magic='other')
            for field in ('name', 'destination', 'source_sha256', 'installed_sha256'):
                bad = copy.deepcopy(records)
                bad[0][field] = 'wrong'
                with self.assertRaises(ValueError):
                    run(bad)
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                run([records[1], *records[1:]])
            load = directory / 'modules.load'
            original = load.read_text()
            for content in ('', original + original, '\n'.join(reversed(names)) + '\n'):
                load.write_text(content)
                with self.assertRaisesRegex(ValueError, 'modules.load'):
                    run()
            load.write_text(original)
            (directory / 'unlisted.ko').write_text('extra')
            with self.assertRaisesRegex(ValueError, 'stage files'):
                run()
