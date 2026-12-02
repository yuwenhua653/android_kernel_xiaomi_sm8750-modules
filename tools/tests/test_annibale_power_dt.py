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


if __name__ == '__main__':
    unittest.main()
