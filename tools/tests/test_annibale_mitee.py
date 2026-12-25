# SPDX-License-Identifier: GPL-2.0-only
"""Offline guardrails for an isolated ABI comparison."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qualify_annibale_mitee as probe


class MiteeTests(unittest.TestCase):
    def test_unknown_sources_and_links(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'core.c').write_text('/* wrong revision */')
            with self.assertRaisesRegex(ValueError, 'source set'):
                probe.read_sources(root)
            (root / 'extra.h').symlink_to('core.c')
            with self.assertRaisesRegex(ValueError, 'only regular'):
                probe.read_sources(root)

    def test_references_must_be_distinct_pinned_images(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'image'
            path.write_text('test')
            with self.assertRaisesRegex(ValueError, 'wrong hyperos4'):
                probe.validate_refs(probe.argparse.Namespace(aosp=path, hyperos4=path))

    @patch.object(probe, 'module_info')
    @patch.object(probe, 'exports')
    def test_reference_requires_all_crcs(self, exports, info):
        symbols = {f'sym{i}': i for i in range(187)}
        info.return_value = ({'name': ['mitee_dlkm']}, symbols)
        exports.return_value = probe.EXPORTS
        report = probe.check_reference('ref', {**symbols, 'helper': 0})
        self.assertEqual(report['additional_imports'], ['helper'])
        with self.assertRaises(ValueError):
            probe.check_reference('ref', {**symbols, 'sym5': 9})
        exports.return_value = {}
        with self.assertRaises(ValueError):
            probe.check_reference('ref', symbols)
