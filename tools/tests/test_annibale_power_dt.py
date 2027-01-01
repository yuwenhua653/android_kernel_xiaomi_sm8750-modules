# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_annibale_power_dt as power


def encode(*values):
    return struct.pack(f'>{len(values)}I', *values)


def decode(value):
    return list(struct.unpack(f'>{len(value) // 4}I', value))


class PowerSupplierTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {
            '/': {}, '/cpus': {},
            '/scmi': {'phandle': encode(1), '#clock-cells': encode(1), 'reg': encode(0x13)},
            '/sdam0': {'phandle': encode(2)}, '/sdam1': {'phandle': encode(3)},
            '/ocp': {'compatible': b'qcom,regulator-ocp-notifier\0', 'nvmem-cells': encode(2, 3)},
        }
        for index in range(69):
            self.nodes[f'/regulator{index}'] = {'phandle': encode(4 + index)}
            self.nodes['/ocp'][f'rail{index}-supply'] = encode(4 + index)
        for index, mpidr in enumerate([0, 0x100, 0x200, 0x300, 0x400, 0x500, 0x10000, 0x10100]):
            self.nodes[f'/cpus/cpu@{mpidr:x}'] = {
                'device_type': b'cpu\0', 'reg': encode(0, mpidr),
                'clocks': encode(1, int(index >= 6)),
            }

    def inspect(self):
        with patch.dict(power.COMPAT, {'qcom,regulator-ocp-notifier': 1}, clear=True):
            return power.inspect(SimpleNamespace(nodes=self.nodes), decode)

    def test_reviewed_cpu_domains_and_ocp_supplies(self):
        self.assertEqual(self.inspect()['cpus'], 8)

    def test_empty_and_multiple_ocp_phandles_do_not_count_as_one_supply(self):
        for value in (b'', encode(4, 5)):
            with self.subTest(value=value):
                self.nodes['/ocp']['rail0-supply'] = value
                with self.assertRaisesRegex(ValueError, 'rail0-supply: expected one regulator'):
                    self.inspect()

    def test_each_cpu_uses_its_assigned_scmi_domain(self):
        self.nodes['/cpus/cpu@10000']['clocks'] = encode(1, 0)
        with self.assertRaisesRegex(ValueError, 'expected SCMI performance domain 1'):
            self.inspect()

    def test_duplicate_mpidr_does_not_cover_a_missing_cpu(self):
        self.nodes['/cpus/cpu@100']['reg'] = encode(0, 0)
        with self.assertRaisesRegex(ValueError, 'duplicate CPU MPIDR'):
            self.inspect()


class ChargingBusTests(unittest.TestCase):
    def test_wired_monitor_requires_explicit_board_and_single_gauge(self):
        charger = {'compatible': b'mca,business_charger\0', 'support-wls': encode(0)}
        monitor = {'compatible': b'mca,vbat_ovp_monitor\0', 'fg_type': encode(0)}
        gauge = {'compatible': b'xiaomi,strategy_fg\0', 'fg_type': encode(0)}
        nodes = {'/': {}, '/soc': {}, '/soc/monitor': monitor, '/soc/bc': charger, '/soc/fg': gauge}
        tree = SimpleNamespace(nodes=nodes)
        self.assertEqual(power.inspect_vbat_monitor(tree, decode)['mca,business_charger'], '/soc/bc')
        for target, key in ((charger, 'support-wls'), (monitor, 'fg_type'), (gauge, 'fg_type')):
            for value in (None, b'', b'\0', encode(1), encode(0, 0)):
                with patch.dict(target), self.assertRaises(ValueError):
                    if value is None:
                        del target[key]
                    else:
                        target[key] = value
                    power.inspect_vbat_monitor(tree, decode)
        with patch.dict(nodes), self.assertRaisesRegex(ValueError, 'siblings'):
            nodes['/bc'] = nodes.pop('/soc/bc')
            power.inspect_vbat_monitor(tree, decode)
        with patch.dict(nodes, {'/soc/bc2': charger}), self.assertRaisesRegex(ValueError, 'one enabled'):
            power.inspect_vbat_monitor(tree, decode)
        for kind in ('platform', 'basic', 'quick'):
            wls = {'compatible': ('mca,' + kind + '_wireless\0').encode()}
            with patch.dict(nodes, {'/soc/wls': wls}):
                with self.assertRaisesRegex(ValueError, 'wireless provider'):
                    power.inspect_vbat_monitor(tree, decode)
                wls['status'] = b'disabled\0'
                power.inspect_vbat_monitor(tree, decode)

    def test_bus_and_charge_pump_constraints(self):
        pins = '/pinctrl'
        nodes = {'/': {}, '/bus5': {}, '/bus6': {},
                 pins: {'phandle': encode(15), '#gpio-cells': encode(2)}}
        symbols = {'tlmm': pins, 'qupv3_se5_i2c': '/bus5', 'qupv3_se6_i2c': '/bus6'}
        pump = {'compatible': b'sc8585_master\0', 'reg': encode(0x6e), 'ic_role': encode(0),
                'cp-int': encode(15, 68, 0), 'cp-nlpm-gpio': encode(15, 110, 0)}
        for prop in ('bus-ovp-threshold', 'usb-ovp-threshold', 'bus-ocp-threshold'):
            pump[prop] = encode(300, 200, 100)
        nodes['/bus5/cp'] = pump
        nodes['/bus5/gauge'] = {'compatible': b'ti,bq27z561_master\0', 'reg': encode(0x55)}
        nodes['/bus6/boost'] = {'compatible': b'hl7603\0', 'reg': encode(0x77)}
        tree = SimpleNamespace(nodes=nodes, symbol=symbols.__getitem__)
        self.assertEqual(power.inspect_charger(tree, decode)['sc8585_master'], '/bus5/cp')
        for node, prop, value in ((pump, 'cp-int', encode(3, 68, 0)),
                                  (pump, 'bus-ovp-threshold', encode(300, 200)),
                                  (nodes['/bus5'], 'status', b'disabled\0'),
                                  (nodes['/bus6/boost'], 'reg', encode(0x55))):
            with self.subTest(prop=prop), patch.dict(node, {prop: value}), self.assertRaises(ValueError):
                power.inspect_charger(tree, decode)


class QmiThermalTests(unittest.TestCase):
    def setUp(self):
        self.sensors = '/soc/qmi-ts-sensors'
        self.cooling = '/soc/qmi-tmd-devices'
        self.nodes = {
            '/': {}, '/soc': {}, '/soc/thermal-zones': {},
            self.sensors: {'compatible': b'qcom,qmi-sensors\0', 'phandle': encode(100)},
            self.sensors + '/modem': {'qcom,instance-id': encode(0), 'qcom,qmi-sensor-names':
                                      b'sdr0_pa\0sdr0\0mmw0\0mmw1\0mmw2\0mmw3\0mmw_ific0\0'},
            self.cooling: {'compatible': b'qcom,qmi-cooling-devices\0'},
        }
        for zone, index in zip(('sdr0_pa', 'sdr0', 'mmw0', 'mmw1', 'mmw2', 'mmw3', 'mmw_ific0'),
                               (72, 38, 46, 47, 48, 49, 50)):
            self.nodes['/soc/thermal-zones/' + zone] = {'thermal-sensors': encode(100, index)}
        for peer, (instance, clients) in power.QMI_COOLERS.items():
            path = self.cooling + '/' + peer
            self.nodes[path] = {'qcom,instance-id': encode(instance)}
            for name in clients:
                self.nodes[path + '/' + name] = {'qcom,qmi-dev-name': name.encode() + b'\0',
                                                '#cooling-cells': encode(2)}
        self.tree = SimpleNamespace(nodes=self.nodes, children=lambda p: [
            key for key in self.nodes if key.rpartition('/')[0] == p])

    def test_reject_mismatched_endpoints(self):
        result = power.inspect_qmi_thermal(self.tree, decode)
        self.assertEqual(result['cooling_clients'], {'modem': 22, 'cdsp': 4})
        for path, key, value in (
                ('/soc/thermal-zones/sdr0_pa', 'thermal-sensors', encode(100, 38)),
                ('/soc/thermal-zones/mmw2', 'thermal-sensors', encode(101, 48)),
                (self.cooling + '/modem', 'qcom,instance-id', encode(67)),
                (self.cooling + '/cdsp/cdsp_hw', 'qcom,qmi-dev-name', b'cdsp_sw\0'),
                (self.cooling + '/modem/bcl', 'status', b'disabled\0'),
                (self.sensors + '/modem', 'qcom,qmi-sensor-names', b'sdr0\0')):
            with self.subTest(path=path), patch.dict(self.nodes[path], {key: value}):
                with self.assertRaises(ValueError):
                    power.inspect_qmi_thermal(self.tree, decode)


if __name__ == '__main__':
    unittest.main()
