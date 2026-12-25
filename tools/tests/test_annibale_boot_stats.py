# SPDX-License-Identifier: GPL-2.0-only
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from annibale_boot_stats import (IMEM, STATS, COUNTER, IMPORTS, CONFIG, BUILTIN,
                                 check_boot, check_config, check_imports, words)
from prepare_annibale_oss_policy import extend, check_board_alias
from annibale_services import BUILD_ONLY


def baseline():
    return {
        '/soc': {},
        IMEM: {'compatible': b'qcom,msm-imem\0', 'reg': words(0x14680000, 4096),
               'ranges': words(0, 0x14680000, 4096), '#address-cells': words(1),
               '#size-cells': words(1)},
        STATS: {'compatible': b'qcom,msm-imem-boot_stats\0', 'reg': words(0x6b0, 32)},
        COUNTER: {'compatible': b'qcom,mpm2-sleep-counter\0',
                  'reg': words(0xc221000, 4096), 'clock-frequency': words(32768)},
    }


class TestBootStats(unittest.TestCase):
    def test_counter_windows(self):
        self.assertEqual(check_boot(baseline())['frequency_hz'], 32768)
        for path, key, value in [
                (STATS, 'reg', words(0x6b0, 12)), (STATS, 'status', b'disabled\0'),
                (IMEM, 'ranges', words(0, 0x14681000, 4096)), (IMEM, '#size-cells', words(2)),
                (IMEM, 'reg', words(0x14680000, 0x400)), ('/soc', 'status', b'disabled\0'),
                (COUNTER, 'clock-frequency', words(0)), (COUNTER, 'reg', words(0xc221001, 4096)),
                (COUNTER, 'clock-frequency', words(32768, 0))]:
            nodes = baseline()
            nodes[path][key] = value
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                check_boot(nodes)
        for path in (STATS, COUNTER):
            with self.assertRaises(ValueError):
                check_boot({**baseline(), '/soc/duplicate': {**baseline()[path], 'status': b'disabled\0'}})

    def test_r68_providers_rejected(self):
        for name, imports in IMPORTS.items():
            check_imports(name, dict.fromkeys(imports).keys())
            for symbol in imports:
                with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                    check_imports(name, imports - {symbol})
        for symbol in ('vm_insert_page', 'zap_vma_ptes'):
            with self.assertRaises(ValueError):
                check_imports('glink_pkt', IMPORTS['glink_pkt'] | {symbol})

    def test_config_and_placement(self):
        flags = ['CONFIG_' + key + '=m' for key in CONFIG]
        flags.extend('CONFIG_' + key + '=y' for key in BUILTIN)
        check_config('\n'.join(flags))
        for flag in flags:
            with self.assertRaises(ValueError):
                check_config('\n'.join(set(flags) - {flag}))
        for family in ('tfa', 'sia'):
            base = ROOT / 'Documentation/xiaomi' / f'annibale-spu-{family}-partitions.json'
            for os4 in (True, False):
                p = extend(json.loads(base.read_bytes()), os4_services=os4)
                owners = [n['name'] for n in p['ownership'] if n['partition'] == 'vendor_dlkm']
                for n in IMPORTS:
                    self.assertNotIn(n, BUILD_ONLY)
                    self.assertEqual(owners.count(n), 1)
                self.assertEqual(set(p['board_requires']['glink_pkt']['modules']),
                                 {'qcom_glink_smem', 'qcom_q6v5_pas'})
                with self.assertRaises(ValueError):
                    check_board_alias(p, 'glink_pkt', [])
                alias = 'of:N*T*Cqcom,glinkpkt'
                self.assertEqual(check_board_alias(p, 'glink_pkt', [alias]), alias)
