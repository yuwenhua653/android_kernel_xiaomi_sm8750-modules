# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from annibale_native_dt import check_avdd_tree
from qualify_annibale_isolated import check_extension, trial_policy


class AvddTests(unittest.TestCase):
    def setUp(self):
        self.path = '/fragment@11/__overlay__/display_gpio_regulator@1'
        self.rail = {'compatible': b'qti-regulator-fixed\0', 'regulator-name': b'display_panel_avdd\0',
                     'phandle': bytes.fromhex('00000003'), 'proxy-supply': bytes.fromhex('00000003'),
                     'qcom,proxy-consumer-enable': b'', 'regulator-boot-on': b'', 'enable-active-high': b'',
                     'regulator-min-microvolt': (5500000).to_bytes(4, 'big'),
                     'regulator-max-microvolt': (5500000).to_bytes(4, 'big')}

    def test_proxy_and_local_fixups(self):
        check_avdd_tree({}, False)
        check_avdd_tree({self.path: self.rail, '/__local_fixups__' + self.path: {'proxy-supply': bytes(4)}}, True)
        for key in self.rail:
            with self.assertRaises(ValueError):
                check_avdd_tree({self.path: {k: v for k, v in self.rail.items() if k != key}}, True)
        for key in ['gpio', 'gpios', 'enable-gpios', 'enable-gpio']:
            with self.assertRaises(ValueError):
                check_avdd_tree({self.path: {**self.rail, key: bytes(12)}}, True)

    def test_shadow_or_duplicate_rail(self):
        with self.assertRaises(ValueError):
            check_avdd_tree({'/soc/display_gpio_regulator@1': self.rail}, False)
        with self.assertRaises(ValueError):
            check_avdd_tree({self.path: self.rail, self.path.replace('@11', '@1'): self.rail}, True)

    def test_trials_leave_the_normal_plan_untouched(self):
        base = {'roots': ['a'], 'ownership': [], 'board_requires': {}}
        policy = trial_policy(base, 'modem')
        self.assertEqual(base, {'roots': ['a'], 'ownership': [], 'board_requires': {}})
        with self.assertRaises(ValueError):
            trial_policy(policy, 'modem')
        normal = {'partitions': {'vendor_dlkm': ['a']}}
        plan = {'partitions': {'vendor_dlkm': policy['roots']}, 'ordering_edges': []}
        check_extension(normal, plan, 'modem')
        plan['ordering_edges'].append({'before': 'msm_memshare', 'after': 'a'})
        with self.assertRaises(ValueError):
            check_extension(normal, plan, 'modem')
