# SPDX-License-Identifier: GPL-2.0-only
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from annibale_observers import check_symbols, check_placement, CONFIG, IMPORTS, PROVIDERS
from prepare_annibale_oss_policy import extend
from qualify_annibale_isolated import GROUPS


class TestObservers(unittest.TestCase):
    def test_four_profiles(self):
        excluded = {n for names in GROUPS.values() for n in names}
        self.assertIn('qti_dmof_scmi', excluded)
        self.assertIn('llcc_heuristics', excluded)
        for family in ('tfa', 'sia'):
            base = json.loads((ROOT / 'Documentation/xiaomi' /
                               f'annibale-spu-{family}-partitions.json').read_bytes())
            for os4 in (False, True):
                policy = extend(base, os4_services=os4)
                self.assertTrue(excluded.isdisjoint(policy['roots']))
                for n in PROVIDERS:
                    self.assertEqual(policy['roots'].count(n), 1)
                    self.assertEqual([o['partition'] for o in policy['ownership'] if o['name'] == n],
                                     ['vendor_dlkm'])
                self.assertEqual(set(policy['board_requires']['llcc_perfmon']['modules']),
                                 {'llcc_qcom', 'qcom_aoss'})
                self.assertIn('qcom_glink_smem', policy['board_requires']['adsp_sleepmon']['modules'])

    def test_missing_or_late_suppliers(self):
        config = '\n'.join('CONFIG_' + key + '=m' for key in CONFIG)
        parts = {'vendor_boot': [n for group in PROVIDERS.values() for n in group],
                 'system_dlkm': [], 'vendor_dlkm': list(PROVIDERS)}
        check_placement(config, {'partitions': parts})
        for supplier in parts['vendor_boot']:
            trial = deepcopy(parts)
            trial['vendor_boot'].remove(supplier)
            with self.assertRaises(ValueError):
                check_placement(config, {'partitions': trial})
            trial['vendor_dlkm'].append(supplier)
            with self.assertRaises(ValueError):
                check_placement(config, {'partitions': trial})
        for key in CONFIG:
            with self.assertRaises(ValueError):
                check_placement(config.replace(key + '=m', key + '=y'), {'partitions': parts})
        for name in PROVIDERS:
            trial = deepcopy(parts)
            trial['vendor_dlkm'].remove(name)
            trial['system_dlkm'].append(name)
            with self.assertRaises(ValueError):
                check_placement(config, {'partitions': trial})

    def test_old_implementations(self):
        for name, symbols in IMPORTS.items():
            check_symbols(name, symbols)
            for item in symbols:
                with self.assertRaises(ValueError):
                    check_symbols(name, symbols - {item})
        with self.assertRaises(ValueError):
            check_symbols('adsp_sleepmon', IMPORTS['adsp_sleepmon'] | {'wait_for_completion'})
