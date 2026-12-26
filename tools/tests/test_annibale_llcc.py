# SPDX-License-Identifier: GPL-2.0-only
from copy import deepcopy
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_llcc import AOSS, GIC, IPCC, LLCC, PERFMON, SCID, check_llcc, check_llcc_rejections


def words(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def baseline(base=0):
    qmp, ipcc, gic = (words(base + value) for value in (0x24, 0x20, 1))
    return {
        '/': {'#address-cells': words(2), '#size-cells': words(2), 'interrupt-parent': gic},
        '/soc': {'#address-cells': words(1), '#size-cells': words(1),
                 'ranges': words(0, 0, 0, 0xffffffff), 'interrupt-parent': gic},
        GIC: {'compatible': b'arm,gic-v3\0', 'interrupt-controller': b'', 'phandle': gic,
              '#interrupt-cells': words(3), 'reg': words(0x16000000, 0x10000, 0x16080000, 0x200000)},
        IPCC: {'compatible': b'qcom,ipcc\0', 'phandle': ipcc, 'reg': words(0x406000, 0x1000),
               'interrupt-controller': b'', '#interrupt-cells': words(3), '#mbox-cells': words(2),
               'interrupts': words(0, 229, 4)},
        '/soc/qcom,ipcc_compute_l0@443000': {'compatible': b'qcom,ipcc\0',
                                             'reg': words(0x443000, 0x1000), 'phandle': words(0x98)},
        AOSS: {'compatible': b'qcom,aoss-qmp\0', 'status': b'ok\0', 'phandle': qmp,
               'reg': words(0xc300000, 0x400), '#clock-cells': words(0),
               'mboxes': ipcc + words(0, 0), 'interrupt-parent': ipcc, 'interrupts': words(0, 0, 1)},
        LLCC: {'compatible': b'qcom,sun-llcc\0', 'status': b'okay\0',
               'reg': words(0x24800000, 0x200000, 0x25800000, 0x200000, 0x24c00000, 0x200000,
                            0x25c00000, 0x200000, 0x26800000, 0x200000, 0x26c00000, 0x200000),
               'reg-names': (b'llcc0_base\0llcc1_base\0llcc2_base\0llcc3_base\0'
                             b'llcc_broadcast_or_base\0llcc_broadcast_and_base\0'),
               'interrupts': words(0, 266, 4), 'cap-based-alloc-and-pwr-collapse': b''},
        PERFMON: {'compatible': b'qcom,llcc-perfmon\0', 'clocks': qmp + words(0),
                  'clock-names': b'qdss_clk\0'},
        SCID: {'compatible': b'qcom,scid-heuristics\0', 'qcom,heuristics-scid': words(32),
               'qcom,freq-threshold-idx': words(11, 10),
               'qcom,frequency-threshold-residency': words(5000, 5000),
               'qcom,scid-heuristics-enabled': b''},
    }


class TestLlcc(unittest.TestCase):
    def test_dynamic_handles_and_non_destructive_rejections(self):
        nodes = baseline()
        before = deepcopy(nodes)
        result = check_llcc(nodes)
        self.assertEqual(json.loads(json.dumps(result)), check_llcc(baseline(0x200)))
        self.assertEqual((result['resource_count'], result['clock_cells']), (6, 0))
        self.assertTrue(result['trailing_zero'])
        self.assertFalse(result['hardware_verified'])
        self.assertEqual(check_llcc_rejections(nodes), 52)
        self.assertEqual(before, nodes)

    def test_required_ancestors_and_providers(self):
        for path in ('/', '/soc', LLCC, AOSS, PERFMON, SCID, GIC, IPCC):
            nodes = baseline()
            nodes[path]['status'] = b'disabled\0'
            with self.subTest(path=path, case='inactive'), self.assertRaises(ValueError):
                check_llcc(nodes)
            del nodes[path]
            with self.subTest(path=path, case='absent'), self.assertRaises(ValueError):
                check_llcc(nodes)

    def test_named_single_qdss_clock_and_ipcc_identity(self):
        nodes = baseline()
        qmp = nodes[AOSS]['phandle']
        for path, key, raw in (
                (PERFMON, 'clocks', qmp), (PERFMON, 'clocks', qmp + words(0, 0)),
                (PERFMON, 'clocks', qmp + words(1)), (PERFMON, 'clocks', words(0, 0)),
                (PERFMON, 'clock-names', b'qdss_clk'), (PERFMON, 'clock-names', b'QDSS_CLK\0'),
                (PERFMON, 'assigned-clocks', qmp), (AOSS, '#clock-cells', words(1)),
                (AOSS, 'mboxes', words(0x98, 0, 0)), (AOSS, 'interrupt-parent', words(0x98)),
                (IPCC, '#mbox-cells', words(0)), (IPCC, 'interrupt-parent', qmp)):
            with self.subTest(path=path, key=key, raw=raw), self.assertRaises(ValueError):
                check_llcc({**nodes, path: {**nodes[path], key: raw}})

    def test_no_duplicate_fallback_or_provider_handle(self):
        nodes = baseline()
        for p in (LLCC, PERFMON, SCID, AOSS, GIC):
            other = {'compatible': b'first\0' + nodes[p]['compatible'].upper(), 'status': b'disabled\0'}
            with self.subTest(path=p), self.assertRaisesRegex(ValueError, 'duplicate'):
                check_llcc({**nodes, '/soc/other': other})
        for p in (AOSS, IPCC, GIC):
            for key in ('phandle', 'linux,phandle', 'ibm,phandle'):
                with self.subTest(path=p, key=key), self.assertRaisesRegex(ValueError, 'ambiguous'):
                    check_llcc({**nodes, '/soc/other': {key: nodes[p]['phandle']}})
            for val in (b'', bytes(4), b'\xff' * 4, words(4, 5)):
                with self.subTest(path=p, value=val), self.assertRaises(ValueError):
                    check_llcc({**nodes, p: {**nodes[p], 'phandle': val}})
        nodes[AOSS]['linux,phandle'] = nodes[AOSS]['phandle']
        check_llcc(nodes)
        nodes[AOSS]['ibm,phandle'] = words(123)
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            check_llcc(nodes)

    def test_banks_and_sibling_policy(self):
        nodes = baseline()
        for path, key in ((LLCC, 'reg'), (LLCC, 'reg-names'), (LLCC, 'cap-based-alloc-and-pwr-collapse'),
                          (SCID, 'qcom,scid-heuristics-enabled'), (SCID, 'qcom,freq-threshold-idx'),
                          (SCID, 'qcom,frequency-threshold-residency')):
            copy = deepcopy(nodes)
            del copy[path][key]
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                check_llcc(copy)
        for i in range(6):
            reg = bytearray(nodes[LLCC]['reg'])
            reg[8 * i + 7] ^= 1
            with self.subTest(bank=i), self.assertRaises(ValueError):
                check_llcc({**nodes, LLCC: {**nodes[LLCC], 'reg': bytes(reg)}})
        with self.assertRaisesRegex(ValueError, 'child'):
            check_llcc({**nodes, LLCC + '/llcc_perfmon@1': {}})

    def test_duplicate_resources_and_aliases(self):
        nodes = baseline()
        for addr in (0x24800000, 0x26c00000, 0xc300000, 0x406000):
            with self.subTest(addr=addr), self.assertRaisesRegex(ValueError, 'bus address'):
                check_llcc({**nodes, '/soc/extra': {'reg': words(0x80, 4, addr, 4)}})
        check_llcc({**nodes, '/soc/other-bus/nested': {'reg': words(0x24800000, 4)}})
        name = PERFMON.encode() + b'\0'
        check_llcc({**nodes, '/aliases': {'monitor0': name}})
        with self.assertRaisesRegex(ValueError, 'duplicate LLCC alias'):
            check_llcc({**nodes, '/aliases': {'monitor0': name, 'monitor1': name}})
