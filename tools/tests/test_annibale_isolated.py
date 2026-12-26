# SPDX-License-Identifier: GPL-2.0-only
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from annibale_qce_inventory import CE, IRQ, MC, NOC, NS, PROVIDERS, SEC, SMMU, SPS, cells
from annibale_qce_inventory import check_qce, check_qce_rejections
from annibale_vendor_coverage import REFERENCE, verify_inventory
from prepare_annibale_oss_policy import extend
from qualify_annibale_isolated import GROUPS, ORDER, REASONS, check_extension, check_extra_aliases, placement, trial_policy


class TestIsolated(unittest.TestCase):
    def test_trial_roots_stay_out_of_base(self):
        inventory = verify_inventory(json.loads((ROOT / 'configs' / REFERENCE).read_bytes()))
        self.assertEqual(set(GROUPS), set(REASONS))
        trial_names = {n for members in GROUPS.values() for n in members}
        self.assertEqual(len(trial_names), 56)
        for ref in inventory.values():
            self.assertTrue(all(n in ref[placement(n)] for n in trial_names))
        for family in ('tfa', 'sia'):
            path = ROOT / 'Documentation/xiaomi' / ('annibale-spu-' + family + '-partitions.json')
            for os4 in (False, True):
                base = extend(json.loads(path.read_bytes()), os4_services=os4)
                before = deepcopy(base)
                for group, members in GROUPS.items():
                    self.assertEqual(len(set(members)), len(members))
                    trial = trial_policy(base, group)
                    self.assertEqual(base, before)
                    self.assertEqual(trial['roots'], base['roots'] + list(members))
                    new = trial['ownership'][len(base['ownership']):]
                    self.assertEqual([r['name'] for r in new], list(members))
                    self.assertTrue(all(r['partition'] == placement(r['name']) for r in new))
                    with self.assertRaises(ValueError):
                        trial_policy(trial, group)

    def test_bus_and_clock_providers(self):
        self.assertEqual(GROUPS['spmi'], ('pmic_glink_debug', 'qcom_i2c_pmic', 'spmi_pmic_arb_debug'))
        self.assertIn('pmic_glink_debug', ORDER['spmi_pmic_arb_debug'])
        self.assertEqual(placement('dcc_v2'), 'vendor_boot')
        self.assertEqual(placement('clk_dummy'), 'vendor_boot')
        self.assertEqual(placement('debugcc_sun'), 'vendor_dlkm')
        self.assertIn('clk_scmi', GROUPS['trace'])
        self.assertIn('qcom_cpucp', ORDER['clk_scmi'])
        for driver in ('coresight_funnel', 'coresight_replicator', 'coresight_tpdm'):
            self.assertTrue({'clk_scmi', 'qcom_aoss'}.issubset(ORDER[driver]))
        self.assertTrue({'arm_smmu', 'qnoc_sun'}.issubset(ORDER['qcedev_mod_dlkm']))

    def test_order_and_no_leakage(self):
        pmic, spmi = GROUPS['pmic']
        base = {'partitions': {'vendor_boot': ['early'], 'vendor_dlkm': ['p', 'q']}}
        trial = {'partitions': {'vendor_boot': ['early'], 'vendor_dlkm': ['p', pmic, 'q', spmi]},
                 'ordering_edges': [{'before': pmic, 'after': spmi}]}
        check_extension(base, trial, 'pmic')
        for wrong in (['p', spmi, pmic, 'q'], ['q', pmic, spmi, 'p'], ['p', 'q', pmic],
                      ['p', 'q', pmic, spmi, 'extra'], ['p', 'q', pmic, spmi, spmi]):
            bad = deepcopy(trial)
            bad['partitions']['vendor_dlkm'] = wrong
            with self.assertRaises(ValueError):
                check_extension(base, bad, 'pmic')
        for part in ('extra', 'vendor_boot'):
            bad = deepcopy(trial)
            bad['partitions'][part] = [pmic]
            with self.assertRaises(ValueError):
                check_extension(base, bad, 'pmic')

    def test_preserve_multicall_names(self):
        from qualify_annibale_isolated import stage_trial
        with tempfile.TemporaryDirectory() as folder, patch('qualify_annibale_isolated.stage') as run:
            root = Path(folder)
            depmod, strip = root / 'depmod', root / 'llvm-strip'
            try:
                depmod.symlink_to('kmod')
                strip.symlink_to('llvm-objcopy')
            except (NotImplementedError, OSError):
                self.skipTest('host cannot create symlinks')
            stage_trial('kernel', 'external', 'spec', 'out', depmod, strip, None)
            run.assert_called_once_with('kernel', 'external', 'spec', 'out',
                                        depmod.absolute(), strip.absolute(), trial_cache=None)

    def test_trial_profiles_stable_order(self):
        from qualify_annibale_isolated import run_trials
        with patch('qualify_annibale_isolated.run_profile', side_effect=lambda *spec: [spec[-2:]]):
            profiles, hits = run_trials(*([None] * 7))
            self.assertEqual(profiles, [('tfa', False), ('tfa', True), ('sia', False), ('sia', True)])
            self.assertEqual(hits, 0)

    def test_trial_strip_cache(self):
        from stage_annibale_android import TrialStripCache

        def strip(args, check):
            self.assertTrue(check)
            Path(args[-2]).write_bytes(b'result')

        with tempfile.TemporaryDirectory() as folder, patch('stage_annibale_android.subprocess.run',
                                                          side_effect=strip) as command:
            root = Path(folder)
            cache = TrialStripCache()
            for index, (tool, source, src_hash, tool_hash) in enumerate((
                    ('llvm-strip', 'a.ko', 'one', 'a'), ('llvm-strip', 'a.ko', 'one', 'a'),
                    ('llvm-strip', 'a.ko', 'two', 'a'), ('llvm-strip', 'a.ko', 'one', 'b'),
                    ('strip', 'a.ko', 'one', 'a'), ('llvm-strip', 'b.ko', 'one', 'a'))):
                dest = root / str(index)
                cache.install(Path(tool), Path(source), dest, src_hash, tool_hash)
                self.assertEqual(dest.read_bytes(), b'result')
                dest.write_bytes(b'changed')
            self.assertEqual(command.call_count, 5)
            self.assertEqual(cache.hits, 1)

    def test_reject_early_trial_in_late_partition(self):
        base = {'partitions': {'vendor_boot': [], 'vendor_dlkm': []}}
        wrong = {'partitions': {'vendor_boot': [], 'vendor_dlkm': list(GROUPS['clocks'])},
                 'ordering_edges': []}
        with self.assertRaises(ValueError):
            check_extension(base, wrong, 'clocks')
        right = {'partitions': {'vendor_boot': ['clk_dummy'], 'vendor_dlkm': ['debugcc_sun']},
                 'ordering_edges': [{'before': 'clk_dummy', 'after': 'debugcc_sun'}]}
        check_extension(base, right, 'clocks')

    def test_aliases(self):
        for name, kinds, extra in (
                ('qcedev_mod_dlkm', ['qcom,qcedev', 'qcom,qcedev,context-bank'], []),
                ('coresight_funnel', ['arm,coresight-static-funnel'], ['amba:d???BB908', 'amba:d???BB9EB']),
                ('coresight_tpdm', ['qcom,coresight-static-tpdm'], ['amba:d???[37BF]B968']),
                ('coresight_replicator', ['arm,coresight-static-replicator', 'arm,coresight-replicator'],
                 ['amba:d???BB909', 'amba:d???BB9EC'])):
            aliases = extra + ['of:N*T*C' + c + tail for c in kinds for tail in ('', 'C*')]
            check_extra_aliases(name, aliases[::-1])
            for wrong in (aliases[1:], aliases[:-1], aliases + aliases[:1], aliases + ['extra']):
                with self.assertRaises(ValueError):
                    check_extra_aliases(name, wrong)


def tree(offset=0):
    nodes = {'/': {}}
    handles = {}
    for i, (path, (name, key, count)) in enumerate(PROVIDERS.items(), 1):
        handles[path] = cells(offset + i)
        nodes[path] = {'compatible': name.encode() + b'\0', key: cells(count), 'phandle': handles[path]}
    nodes['/soc'] = {'interrupt-parent': handles[IRQ], '#address-cells': cells(1), '#size-cells': cells(1)}
    nodes[SPS] = {'compatible': b'qcom,msm-sps-4k\0', 'qcom,pipe-attr-ee': b''}
    nodes[CE] = {'compatible': b'qcom,qcedev\0', 'reg': cells(0x1de0000, 0x20000, 0x1dc4000, 0x28000),
                 'reg-names': b'crypto-base\0crypto-bam-base\0', 'interrupts': cells(0, 272, 4),
                 'interconnect-names': b'data_path\0',
                 'interconnects': handles[NOC] + cells(41) + handles[MC] + cells(513),
                 'iommus': handles[SMMU] + cells(1152, 0) + handles[SMMU] + cells(1153, 0),
                 'qcom,iommu-dma': b'atomic\0', 'qcom,smmu-s1-enable': b'', 'dma-coherent': b'',
                 'qcom,ce-hw-shared': b'', 'qcom,no-clock-support': b'', 'qcom,no-clk-gating': b''}
    nodes[NS] = {'compatible': b'qcom,qcedev,context-bank\0', 'label': b'ns_context\0',
                 'iommus': handles[SMMU] + cells(1153, 0), 'dma-coherent': b''}
    nodes[SEC] = {'compatible': b'qcom,qcedev,context-bank\0', 'label': b'secure_context\0',
                  'iommus': handles[SMMU] + cells(1155, 0), 'dma-noncoherent': b'',
                  'qcom,secure-context-bank': b'', 'qcom,iommu-vmid': cells(9)}
    return nodes


class TestQceInventory(unittest.TestCase):
    def test_reference_equivalent_after_renumber(self):
        nodes = tree()
        before = deepcopy(nodes)
        self.assertEqual(check_qce(nodes), check_qce(tree(200)))
        self.assertEqual(check_qce_rejections(nodes), 25)
        self.assertEqual(nodes, before)

    def test_missing_nodes_and_conflicts(self):
        for path in tree():
            nodes = tree()
            del nodes[path]
            with self.assertRaises(ValueError):
                check_qce(nodes)
        for path, key, value in ((SEC, 'label', b'ns_context\0'), (MC, 'linux,phandle', cells(50)),
                                 (SMMU, 'phandle', cells(0xffffffff)), (IRQ, '#interrupt-cells', cells(1))):
            nodes = tree()
            nodes[path][key] = value
            with self.assertRaises(ValueError):
                check_qce(nodes)
