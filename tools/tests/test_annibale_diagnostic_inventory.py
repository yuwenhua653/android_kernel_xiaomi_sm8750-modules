# SPDX-License-Identifier: GPL-2.0-only
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_diagnostic_inventory as diag


def tree(offset=0):
    refs = {}

    def ref(path):
        return refs.setdefault(path, diag.cells(len(refs) + offset + 1))

    nodes = diag.describe(ref)
    nodes['/'] = {}
    for path, key in refs.items():
        nodes.setdefault(path, {})['phandle'] = key
    for path in list(nodes):
        while path:
            path = path.rpartition('/')[0]
            if path:
                nodes.setdefault(path, {})
    for table in diag.EXPECTED.values():
        for compatible, paths in table.items():
            for path in paths:
                props = nodes.setdefault(path, {})
                props['compatible'] = props.get('compatible', b'') + compatible.encode() + b'\0'
    del nodes[diag.CLOCKS['gxclkctl']]['#clock-cells']
    return nodes


class TestDiagnostics(unittest.TestCase):
    def test_board_reference(self):
        nodes = tree()
        before = deepcopy(nodes)
        report = diag.check_diagnostics(nodes)
        self.assertEqual(report, diag.check_diagnostics(tree(100)))
        self.assertEqual(report['bindings']['sys_pm_vx'], [diag.PM])
        self.assertEqual(len(report['bindings']), 15)
        self.assertEqual(sum(map(len, report['bindings'].values())), 27)
        self.assertEqual(report['glink_probe_children'], 0)
        self.assertEqual(report['gxclkctl_clock_cells'], 'missing')
        self.assertFalse(report['runtime_validated'])
        self.assertEqual(diag.check_diagnostic_rejections(nodes), 41)
        self.assertEqual(before, nodes)

    def test_identity_only_bindings(self):
        nodes = tree()
        report = diag.check_diagnostics(nodes)
        self.assertEqual(report['identity_only'], ['bootmonitor', 'qcom_iommu_debug', 'tz_log_dlkm'])
        self.assertEqual(len(report['bindings']['qcom_iommu_debug']), 8)
        path = diag.IOMMU_PARENT + '/usecase0_apps'
        for bad in (dict(nodes, extra=nodes[path]), {**nodes, path: {'compatible': b'other'}}):
            with self.assertRaises(ValueError):
                diag.check_diagnostics(bad)

    def test_no_substitution(self):
        for path, field, value in (
                (diag.PDP1, 'phandle', diag.cells(0)), (diag.CC, 'clocks', bytes(80)),
                (diag.IMEM, 'reg', diag.cells(0xaf8, 4)), (diag.THERMAL, 'reg', diag.cells(0, 1)),
                (diag.POOL, 'alignment', diag.cells(0, 4096)), ('/reserved-memory', 'status', b'disabled\0'),
                (diag.AOSS, 'status', b'disabled\0')):
            nodes = tree()
            nodes[path][field] = value
            with self.assertRaises(ValueError):
                diag.check_diagnostics(nodes)
