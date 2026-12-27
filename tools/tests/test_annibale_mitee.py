# SPDX-License-Identifier: GPL-2.0-only
"""Offline guardrails for an isolated ABI comparison."""
import hashlib
import json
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


class MiteeAbiTests(unittest.TestCase):
    def setUp(self):
        self.symbols = {f'sym{i}': i for i in range(187)}
        digest = hashlib.sha256(json.dumps(self.symbols, sort_keys=True).encode()).hexdigest()
        self.enterContext(patch.object(probe, 'PAIR_SHA256', digest))
        self.info = self.enterContext(patch.object(probe, 'module_info'))
        self.info.return_value = ({'name': ['mitee_dlkm']}, self.symbols)
        self.exports = self.enterContext(patch.object(probe, 'exports', return_value=probe.EXPORTS))

    def test_original_and_pinned_reports_match(self):
        for extra in ({}, {'__sw_hweight32': 123}):
            with self.subTest(extra=extra):
                actual = {**self.symbols, **extra}
                report = probe.check_reference('ref', actual)
                self.assertEqual(report, probe.check_pinned_pairs(actual))
                self.assertEqual(report['matching_imports'], 187)
                self.assertEqual(report['matching_exports'], 3)
                self.assertEqual(report['additional_imports'], sorted(extra))

    def test_both_modes_reject_import_drift(self):
        missing = self.symbols.copy()
        del missing['sym5']
        for actual in (missing, {**missing, '__sw_hweight32': 1},
                       {**self.symbols, 'sym5': 9}, {**self.symbols, 'helper': 1},
                       {**self.symbols, '__sw_hweight32': 1, 'other': 0}):
            with self.assertRaises(ValueError):
                probe.check_reference('ref', actual)
            with self.assertRaises(ValueError):
                probe.check_pinned_pairs(actual)

    def test_reference_and_candidate_cannot_drift_together(self):
        changed = {**self.symbols, 'sym5': 9}
        self.info.return_value = ({'name': ['mitee_dlkm']}, changed)
        with self.assertRaisesRegex(ValueError, 'digest'):
            probe.check_reference('ref', changed)
        with self.assertRaisesRegex(ValueError, 'reference import'):
            probe.check_reference('ref', self.symbols)

    def test_reference_identity_and_exports(self):
        self.info.return_value = ({'name': ['wrong']}, self.symbols)
        with self.assertRaises(ValueError):
            probe.check_reference('ref', self.symbols)
        self.info.return_value = ({'name': ['mitee_dlkm']}, self.symbols)
        self.exports.return_value = {}
        with self.assertRaises(ValueError):
            probe.check_reference('ref', self.symbols)
