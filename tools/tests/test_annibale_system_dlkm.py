# SPDX-License-Identifier: GPL-2.0-only
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from annibale_system_dlkm import (COMMON, EARLY, NETWORK, FIRMWARE, check_connectivity,
                                   compare_stock)
from prepare_annibale_oss_policy import extend


def base(family):
    return json.loads((ROOT / 'Documentation/xiaomi' /
                       f'annibale-spu-{family}-partitions.json').read_bytes())


def records(root='/out/kernel/'):
    rows = {n: dict(path=root + path + '.ko', depends=deps.split(),
                    softdep=[], firmware=sorted(FIRMWARE) if n == 'r8152' else [])
            for n, (path, deps) in NETWORK.items()}
    for name, path in [('rfkill', 'net/rfkill/rfkill.ko'), ('libarc4', 'lib/crypto/libarc4.ko'),
                       ('zram', 'drivers/block/zram/zram.ko'), ('zsmalloc', 'mm/zsmalloc.ko')]:
        rows[name] = {'path': root + path}
    return rows


def owners(policy):
    return {row['name']: row['partition'] for row in policy['ownership']}


class ConnectivityTests(unittest.TestCase):
    def test_arbitrary_output_name_with_a_single_verified_kernel_root(self):
        policy = extend(base('tfa'), os4_services=True, os4_connectivity=True)
        check_connectivity(policy, records('/work/obj/'), owners(policy), set())
        for name in ('rfkill', 'libarc4', 'zram', 'zsmalloc', *NETWORK):
            rows = records()
            rows[name]['path'] = rows[name]['path'].replace('/out/', '/other/')
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_connectivity(policy, rows, owners(policy), set())

    def test_two_families_and_independent_selection(self):
        for family in ('tfa', 'sia'):
            before = base(family)
            policy = extend(before, os4_services=True, os4_connectivity=True)
            original = extend(before, os4_services=True)
            self.assertEqual(base(family), before)
            self.assertEqual(22, len(NETWORK))
            self.assertEqual(set(policy['roots']) - set(original['roots']), NETWORK.keys())
            self.assertEqual(owners(policy), {**owners(original), **dict.fromkeys(NETWORK, 'system_dlkm')})
            self.assertEqual(policy['board_requires'], original['board_requires'])
            check_connectivity(policy, records(), owners(policy), set())
            check_connectivity(original, records(), owners(original), set())
            with self.assertRaisesRegex(ValueError, 'requires'):
                extend(before, os4_connectivity=True)
            with self.assertRaisesRegex(ValueError, 'unselected'):
                check_connectivity(original, records(), owners(policy), set())

    def test_bad_path_dependency_and_firmware(self):
        policy = extend(base('tfa'), os4_services=True, os4_connectivity=True)
        for name in NETWORK:
            for key, value in [('depends', ['extra']), ('path', '/external/' + name + '.ko'),
                               ('softdep', ['pre: unknown']), ('firmware', ['extra.bin'])]:
                with self.subTest(name=name, field=key), self.assertRaises(ValueError):
                    m = records()
                    m[name][key] = value
                    check_connectivity(policy, m, owners(policy), set())

    def test_partition_moves_and_incorrect_reference(self):
        policy = extend(base('sia'), os4_services=True, os4_connectivity=True)
        for name in NETWORK.keys() | COMMON | EARLY:
            with self.assertRaisesRegex(ValueError, 'partition'):
                check_connectivity(policy, records(), {**owners(policy), name: 'vendor_dlkm'}, set())
            with self.assertRaisesRegex(ValueError, 'builtin'):
                check_connectivity(policy, records(), owners(policy), {name})
        for key in ('os4_services', 'system_connectivity'):
            with self.assertRaisesRegex(ValueError, 'profile'):
                check_connectivity({**policy, key: 1}, records(), owners(policy), set())
        wrong = copy.deepcopy(policy)
        wrong['reference']['oss_placement']['system_load_sha256'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'profile'):
            check_connectivity(wrong, records(), owners(policy), set())
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'modules.load').write_text('bluetooth.ko\n')
            with self.assertRaisesRegex(ValueError, 'stock list'):
                compare_stock(Path(tmp), {}, {})

    def test_acyclic_and_no_unresolved_providers(self):
        ready = set(COMMON)
        for _ in range(len(NETWORK)):
            ready.update(n for n, (_, deps) in NETWORK.items() if set(deps.split()) <= ready)
        self.assertEqual(ready, COMMON | NETWORK.keys())
        self.assertEqual(set(NETWORK['hci_uart'][1].split()), {'bluetooth', 'btbcm', 'btqca'})
        self.assertEqual(set(NETWORK['r8153_ecm'][1].split()), {'usbnet', 'cdc_ether', 'r8152'})
        self.assertEqual(NETWORK['nfc'][1], 'rfkill')


class InventoryTests(unittest.TestCase):
    def fixture(self):
        m = records()
        for n in EARLY | COMMON | {'ftdi_sio'}:
            m[n] = {'depends': [], 'softdep': []}
        m['zram']['depends'] = ['zsmalloc']
        m['ftdi_sio']['depends'] = ['usbserial']
        rec = {n: {'installed': 'vendor_boot' if n in EARLY else 'system_dlkm'} for n in m}
        rec['ftdi_sio']['installed'] = None
        return rec, m

    def test_disposable_superset_keeps_two_providers_early(self):
        from qualify_annibale_system import order_inventory
        rec, m = self.fixture()
        order = order_inventory(rec, m)
        self.assertEqual(set(order), m.keys() - EARLY)
        self.assertLess(order.index('usbserial'), order.index('ftdi_sio'))
        self.assertIsNone(rec['ftdi_sio']['installed'])

    def test_inventory_rejects_wrong_stages_and_missing_providers(self):
        from qualify_annibale_system import order_inventory
        for n, deps in [('ftdi_sio', ['absent']), ('zram', ['usbserial']),
                        ('bluetooth', ['nfc']), ('nfc', ['rfkill', 'rfkill'])]:
            rec, m = self.fixture()
            m[n]['depends'] = deps
            if n == 'bluetooth':
                m['nfc']['depends'] = ['bluetooth']
            with self.assertRaises(ValueError):
                order_inventory(rec, m)
        rec, m = self.fixture()
        rec['zram']['installed'] = 'system_dlkm'
        with self.assertRaisesRegex(ValueError, 'misplaced'):
            order_inventory(rec, m)
