# SPDX-License-Identifier: GPL-2.0-only
from copy import deepcopy
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_sleepmon import ADSP, SLEEPMON, check_sleepmon, check_sleepmon_rejections


def baseline(handle=0x8a):
    ref = struct.pack('>I', handle)
    return {
        '/': {},
        '/soc': {'status': b'okay\0'},
        SLEEPMON: {'compatible': b'qcom,adsp-sleepmon\0', 'qcom,rproc-handle': ref},
        ADSP: {'compatible': b'qcom,sun-adsp-pas\0', 'status': b'ok\0', 'phandle': ref,
               'reg': struct.pack('>II', 0x03000000, 0x10000)},
    }


class TestSleepmon(unittest.TestCase):
    def test_dynamic_reference_and_mutations(self):
        nodes = baseline()
        original = deepcopy(nodes)
        report = check_sleepmon(nodes)
        self.assertEqual(json.loads(json.dumps(report)), check_sleepmon(baseline(0x127a)))
        self.assertEqual(report['remoteproc'], '/soc/remoteproc-adsp@03000000')
        self.assertFalse(report['hardware_verified'])
        self.assertEqual(check_sleepmon_rejections(nodes), 20)
        self.assertEqual(nodes, original)

    def test_missing_or_disabled_paths(self):
        for path in ('/', '/soc', SLEEPMON, ADSP):
            nodes = baseline()
            nodes[path]['status'] = b'fail\0'
            with self.subTest(path=path, case='inactive'), self.assertRaises(ValueError):
                check_sleepmon(nodes)
            del nodes[path]
            with self.subTest(path=path, case='absent'), self.assertRaises(ValueError):
                check_sleepmon(nodes)

    def test_ambiguous_binding_or_phandle(self):
        for path in (SLEEPMON, ADSP):
            nodes = baseline()
            nodes['/soc/extra'] = {'status': b'disabled\0',
                                   'compatible': b'other\0' + nodes[path]['compatible'].upper()}
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'duplicate'):
                check_sleepmon(nodes)
        for key in ('phandle', 'linux,phandle', 'ibm,phandle'):
            nodes = baseline()
            nodes['/soc/extra'] = {key: nodes[ADSP]['phandle']}
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'ambiguous'):
                check_sleepmon(nodes)
        nodes = baseline()
        nodes[ADSP]['linux,phandle'] = nodes[ADSP]['phandle']
        check_sleepmon(nodes)
        nodes[ADSP]['linux,phandle'] = struct.pack('>I', 0x8b)
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            check_sleepmon(nodes)

    def test_invalid_reference(self):
        for ref in (b'', bytes(3), bytes(4), b'\xff' * 4, bytes(8)):
            nodes = baseline()
            nodes[ADSP]['phandle'] = nodes[SLEEPMON]['qcom,rproc-handle'] = ref
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                check_sleepmon(nodes)
        nodes = baseline()
        nodes['/soc/cdsp'] = {'phandle': struct.pack('>I', 0x8b)}
        nodes[SLEEPMON]['qcom,rproc-handle'] = nodes['/soc/cdsp']['phandle']
        with self.assertRaises(ValueError):
            check_sleepmon(nodes)

    def test_policy_overrides_including_zero_and_default_values(self):
        for name in ('panic_lpm', 'panic_lpi', 'adsp_panic_lpm', 'adsp_panic_lpi',
                     'adsp_panic_lpm_overall'):
            for raw in (b'', bytes(4)):
                nodes = baseline()
                nodes[SLEEPMON]['qcom,enable_' + name] = raw
                with self.subTest(name=name, raw=raw), self.assertRaisesRegex(ValueError, 'policy'):
                    check_sleepmon(nodes)
        for name, value in [('wait_time_lpm', 5), ('wait_time_lpi', 15),
                            ('wait_time_lpm_overall', 60), ('min_required_resumes', 5)]:
            nodes = baseline()
            nodes[SLEEPMON]['qcom,' + name] = struct.pack('>I', value)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'policy'):
                check_sleepmon(nodes)
