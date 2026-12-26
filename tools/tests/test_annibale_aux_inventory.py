# SPDX-License-Identifier: GPL-2.0-only
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_aux_inventory import (ADSP, AOSS, ARB, BATTERY, BRIDGE, BUS, EDGE, ENDPOINT, GLINK,
                                    I2C, LOG, SPMI, TLMM, TUI, ULOG, VM, cells, check_aux,
                                    check_aux_aliases, check_aux_rejections)


def baseline(offset=0):
    tlmm, spmi, bridge, clock = [cells(offset + i) for i in range(1, 5)]
    gpios = (86, 87, 98, 97, 48, 49, 50, 51, 161, 162, 100, 28, 29, 30, 31, 88)
    bus = {'#address-cells': cells(2), '#size-cells': cells(0)}
    nodes = {
        '/': {}, '/soc': {'#address-cells': cells(1), '#size-cells': cells(1)},
        VM: {'compatible': b'qcom,tlmm-vm-mem-access\0', 'qcom,master': b''},
        TUI: {'qcom,vmid': cells(45), 'qcom,label': cells(8),
              'tlmm-vm-gpio-list': b''.join(tlmm + cells(pin, 0) for pin in gpios)},
        TLMM: {'compatible': b'qcom,sun-tlmm\0', '#gpio-cells': cells(2), 'phandle': tlmm,
               'gpio-controller': b'', 'qcom,gpios-reserved': cells(36, 37, 38, 39, 74)},
        SPMI: {'compatible': b'qcom,spmi-pmic-arb\0', 'qcom,bus-id': cells(0), 'phandle': spmi,
               'qcom,channel': cells(0), 'qcom,ee': cells(0)},
        ADSP: {'compatible': b'qcom,sun-adsp-pas\0', 'status': b'ok\0'},
        EDGE: {'label': b'adsp\0', 'transport': b'smem\0', 'qcom,remote-pid': cells(2),
               'qcom,glink-label': b'lpass\0'},
        ENDPOINT: {'qcom,glink-channels': b'PMIC_LOGS_ADSP_APPS\0'},
        LOG: {'compatible': b'qcom,qti-pmic-glink\0', 'qcom,pmic-glink-channel': b'PMIC_LOGS_ADSP_APPS\0'},
        BATTERY: {'compatible': b'qcom,battery-debug\0'},
        ULOG: {'compatible': b'qcom,charger-ulog-glink\0'},
        GLINK: {'compatible': b'qcom,pmic-glink-debug\0', 'depends-on-supply': spmi,
                '#address-cells': cells(1), '#size-cells': cells(0)},
        BUS: {**bus, 'reg': cells(0)},
        BRIDGE: {'compatible': b'qcom,spmi-pmic\0', 'reg': cells(7, 0), 'phandle': bridge,
                 'qcom,can-sleep': b''},
        I2C: {'reg': cells(0x106), 'qcom,bus-type': b'i2c\0',
              '#address-cells': cells(1), '#size-cells': cells(0)},
        AOSS: {'compatible': b'qcom,aoss-qmp\0', '#clock-cells': cells(0), 'phandle': clock},
        ARB: {**bus, 'compatible': b'qcom,spmi-pmic-arb-debug\0', 'depends-on-supply': spmi,
              'depends-on2-supply': bridge, 'clock-names': b'core_clk\0', 'clocks': clock,
              'reg': cells(0x10b14000, 0x60, 0x221c8784, 4), 'reg-names': b'core\0fuse\0',
              'qcom,fuse-enable-bit': cells(18)},
    }
    for chip in ('pmk8550@0', 'pm8550@1', 'pm8550ve@3', 'pmd802x@4', 'pm8550vs@5',
                 'pm8550ve@6', 'pmih010x@7', 'pm8550ve@8', 'pm8550vs@9', 'pmr735d@a',
                 'pm8010@c', 'pm8010@d'):
        nodes[ARB + '/' + chip] = {'compatible': b'qcom,spmi-pmic\0', 'qcom,can-sleep': b'',
                                   'reg': cells(int(chip.split('@')[1], 16), 0)}
    for chip in ('idt9418@3b', 'smb1501@68', 'smb1501@69'):
        nodes[I2C + '/qcom,' + chip] = {'compatible': b'qcom,i2c-pmic\0', 'qcom,can-sleep': b'',
                                        'reg': cells(int(chip.split('@')[1], 16))}
    return nodes


class TestAuxInventory(unittest.TestCase):
    def test_report_is_stable_and_input_unchanged(self):
        tree = baseline()
        original = deepcopy(tree)
        report = json.loads(json.dumps(check_aux(tree)))
        self.assertEqual(check_aux(baseline(350)), report)
        self.assertEqual(report['gh_tlmm_vm_mem_access']['gpio_count'], 16)
        self.assertEqual(report['pmic_glink_debug']['supply'], SPMI)
        self.assertEqual(report['spmi_pmic_arb_debug']['supplies'], [SPMI, BRIDGE])
        self.assertEqual(report['spmi_pmic_arb_debug']['fuse_state'], 'unknown')
        self.assertEqual(check_aux_rejections(tree), 40)
        self.assertEqual(tree, original)

    def test_alias_sets(self):
        for name, kinds in [
                ('gh_tlmm_vm_mem_access', ('tlmm-vm-mem-access',)),
                ('pmic_glink_debug', ('pmic-glink-debug', 'spmi-glink-debug', 'i2c-glink-debug')),
                ('spmi_pmic_arb_debug', ('spmi-pmic-arb-debug',))]:
            aliases = ['of:N*T*Cqcom,' + kind + suffix for kind in kinds for suffix in ('', 'C*')]
            if name == 'spmi_pmic_arb_debug':
                aliases.append('platform:' + name)
            check_aux_aliases(name, reversed(aliases))
            for invalid in (aliases[:-1], aliases + [aliases[0]], aliases + ['platform:other']):
                with self.subTest(name=name, aliases=invalid), self.assertRaises(ValueError):
                    check_aux_aliases(name, invalid)
        for alias in ('tlmm-vm-mem-access', 'spmi-pmic-arb-debug', 'i2c-glink-debug'):
            extra = {'compatible': b'fallback\0qcom,' + alias.encode() + b'\0'}
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                check_aux({**baseline(), '/soc/other': extra})

    def test_log_clients_and_i2c_match_tables(self):
        report = check_aux(baseline())
        for name, expected, compatible in [
                ('qti_battery_debug', BATTERY, 'qcom,battery-debug'),
                ('charger_ulog_glink', ULOG, 'qcom,charger-ulog-glink')]:
            self.assertEqual(report[name]['path'], expected)
            self.assertEqual(report[name]['parent'], LOG)
            check_aux_aliases(name, [])
            with self.assertRaises(ValueError):
                check_aux_aliases(name, ['of:N*T*C' + compatible])
            with self.assertRaises(ValueError):
                check_aux({**baseline(), '/soc/duplicate': {'compatible': compatible.encode() + b'\0'}})
        expected = [I2C + '/qcom,' + node for node in ('idt9418@3b', 'smb1501@68', 'smb1501@69')]
        self.assertEqual(report['qcom_i2c_pmic']['paths'], expected)
        check_aux_aliases('qcom_i2c_pmic', ['i2c:i2c-pmic', 'i2c:i2c_pmic'])
        for bad in ([], ['i2c:i2c_pmic'], ['of:N*T*Cqcom,i2c-pmic']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_aux_aliases('qcom_i2c_pmic', bad)
        with self.assertRaises(ValueError):
            check_aux({**baseline(), '/soc/other': {'compatible': b'qcom,i2c-pmic\0'}})
        with self.assertRaises(ValueError):
            check_aux({**baseline(), expected[0] + '/extra': {}})

    def test_supplies_and_gpio_identity(self):
        tree = baseline()
        pins = tree[TUI]['tlmm-vm-gpio-list']
        for path, key, value in [
                (SPMI, 'phandle', cells(0xffffffff)), (TLMM, 'phandle', cells(0)),
                (AOSS, 'linux,phandle', cells(50)), ('/soc/other', 'ibm,phandle', cells(3)),
                (GLINK, 'depends-on-supply', cells(3)), (ARB, 'depends-on-supply', cells(3)),
                (ARB, 'depends-on2-supply', cells(2)), (ARB, 'qcom,fuse-disable-bit', cells(0)),
                (ARB, 'reg-names', b'fuse\0core\0'), (ARB, 'reg', tree[ARB]['reg'][:8]),
                (VM, 'qcom,rm-mem-handle', cells(0, 0)), (TUI, 'tlmm-vm-gpio-list', pins[12:] + pins[:12]),
                (TUI, 'tlmm-vm-gpio-list', pins[:-4] + cells(1)), (TLMM, 'qcom,gpios-reserved', cells(86)),
                (EDGE, 'qcom,remote-pid', cells(1)), ('/soc/other', 'qcom,glink-channels', b'PMIC_LOGS_ADSP_APPS\0'),
                (I2C + '/qcom,smb1501@69', 'reg', cells(0x68)), (ARB + '/extra', 'reg', cells(14, 0))]:
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                check_aux({**tree, path: {**tree.get(path, {}), key: value}})

    def test_missing_nodes(self):
        for path in baseline():
            tree = baseline()
            del tree[path]
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_aux(tree)
