# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_restart_wifi as hw
from prepare_annibale_oss_policy import PROFILE, check_board_alias


def active(nodes, path):
    return nodes[path].get('status', b'okay\0') == b'okay\0'


class RestartWifiTests(unittest.TestCase):
    def setUp(self):
        w = hw.words
        self.nodes = {
            hw.CELL: {'phandle': w(1), 'reg': w(0x48, 1), 'bits': w(1, 7)},
            hw.PON: {'compatible': b'qcom,pmic-pon-log\0', 'nvmem': w(2, 3),
                     'nvmem-names': b'pon_log0\0pon_log1\0'},
            hw.RESET: {'compatible': b'qcom,reboot-reason\0', 'nvmem-cells': w(1),
                       'nvmem-cell-names': b'restart_reason\0'},
            hw.GIC: {'compatible': b'arm,gic-v3\0', 'reg': w(0x16000000, 0x10000, 0x16080000, 0x200000)},
            hw.RESUME: {'compatible': b'qcom,show-resume-irqs\0', 'reg': w(0x16000000, 0x10000)},
            hw.WLAN: {'compatible': b'qcom,cnss-kiwi\0', 'reg': w(0xb0000000, 0x10000)},
            hw.MHI: {'compatible': b'qcom,qrtr-mhi\0', 'qcom,dev-id': w(0x1107),
                     'qcom,net-id': w(1), 'qcom,low-latency': b''}}
        for index, (path, addr) in enumerate(((hw.LOG0, 0x7400), (hw.LOG1, 0x7500), (hw.BANK, 0x7100)), 2):
            self.nodes[path] = {'phandle': w(index), 'reg': w(addr), 'compatible': b'qcom,spmi-sdam\0'}
        self.parts = {'vendor_boot': [*hw.BUS, *hw.EARLY, 'qrtr'],
                      'vendor_dlkm': ['mhi', 'qrtr_mhi', 'cnss2', 'qca_cld3_kiwi_v2', 'msm_show_resume_irq']}

    def test_resources(self):
        self.assertEqual(hw.inspect_board(self.nodes, active)['wifi_pci_device'], '0x1107')
        self.assertEqual(hw.reject_mutations(self.nodes, active), 19)
        for path in [hw.MHI, hw.CELL, hw.GIC, hw.LOG0, hw.PON]:
            with self.assertRaises(ValueError):
                hw.inspect_board(dict(self.nodes, duplicate=self.nodes[path]), active)

    def test_ipcr_not_ipcrtr(self):
        policy = {'oss_profile': PROFILE}
        with self.assertRaises(ValueError):
            check_board_alias(policy, 'qrtr_mhi', ['rpmsg:IPCRTR'])
        self.assertEqual(check_board_alias(policy, 'qrtr_mhi', ['mhi:IPCR']), 'mhi:IPCR')

    def test_order(self):
        hw.check_order(self.parts)
        for partition, names in self.parts.items():
            for i in range(len(names)):
                with self.assertRaises(ValueError):
                    hw.check_order({**self.parts, partition: names[:i] + names[i+1:]})
            with self.assertRaises(ValueError):
                hw.check_order({**self.parts, partition: names[::-1]})

    def test_config_and_imports(self):
        plan = {'partitions': self.parts}
        report = {'modules': {name: {'path': name + '.ko'} for name in hw.IMPORTS}}
        cfg = '\n'.join('CONFIG_' + k + '=m' for k in hw.CONFIG)
        imports = {name: dict.fromkeys(symbols) for name, symbols in hw.IMPORTS.items()}

        def read(path):
            return {'name': [path.stem]}, imports[path.stem]

        with patch.object(hw, 'module_info', read):
            hw.check_providers(cfg, plan, report)
            for key in hw.CONFIG:
                with self.assertRaises(ValueError):
                    hw.check_providers(cfg.replace(key + '=m', key + '=y'), plan, report)
            for name, symbols in hw.IMPORTS.items():
                for k in symbols:
                    del imports[name][k]
                    with self.assertRaises(ValueError):
                        hw.check_providers(cfg, plan, report)
                    imports[name][k] = None
