# SPDX-License-Identifier: GPL-2.0-only
"""Run the R72 eligibility checks with damaged partition plans and providers."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import annibale_media_wifi as hw
from annibale_vendor_coverage import verify_inventory, REFERENCE
from prepare_annibale_oss_policy import alias_record, extend


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.cfg = ['CONFIG_' + opt + '=m' for opt in hw.CONFIG]
        self.parts = {'vendor_boot': [], 'system_dlkm': ['libarc4'],
                      'vendor_dlkm': ['cfg80211', 'qca_cld3_kiwi_v2', 'hdmi_dlkm', 'q6_dlkm',
                                      'mac80211', 'drm_dp_aux_bus', 'snd_soc_hdmi_codec']}
        self.modules = {n: dict(path='/out/' + path, depends=[], softdep=[])
                        for n, path in hw.PATHS.items()}
        self.modules['mac80211']['depends'] = ['libarc4', 'cfg80211']
        self.imports = copy.deepcopy(hw.IMPORTS)
        self.imports['drm_dp_aux_bus'].update(('device_initialize', 'device_add'))
        self.exports = {'q6_dlkm': hw.Q6_EXPORTS.copy(),
                        'mac80211': {'ieee80211_register_hw': 1, 'ieee80211_unregister_hw': 2}}

        def read(path):
            name = path.stem.replace('-', '_')
            return {'name': [name]}, dict.fromkeys(self.imports[name])

        self.enterContext(patch.object(hw, 'module_info', read))
        self.enterContext(patch.object(hw, 'exports', lambda p: self.exports[p.stem]))

    def check(self, parts=None, cfg=None, modules=None, release='new'):
        hw.check_services('\n'.join(cfg if cfg is not None else self.cfg),
                          {'partitions': parts or self.parts},
                          {'modules': modules or self.modules, 'release': release})

    def test_reference_placements(self):
        inventory = verify_inventory(json.loads((ROOT / 'configs' / REFERENCE).read_bytes()))
        for family in ('sia', 'tfa'):
            base = json.loads((ROOT / 'Documentation/xiaomi' /
                               f'annibale-spu-{family}-partitions.json').read_bytes())
            for rom in ('hyperos4', 'aosp'):
                policy = extend(base, os4_services=rom == 'hyperos4')
                for name in hw.PATHS:
                    owner = 'system_dlkm' if name == 'libarc4' else 'vendor_dlkm'
                    self.assertEqual([x['partition'] for x in policy['ownership'] if x['name'] == name],
                                     [owner])
                    self.assertEqual(policy['roots'].count(name), 1)
                    if owner == 'vendor_dlkm':
                        self.assertIn(name, inventory[rom][owner])

    def test_all_bus_labels_and_alias_mixups(self):
        for name, kind, value in [('snd_soc_hdmi_codec', 'platform', 'hdmi-audio-codec'),
                                  ('hdmi_dlkm', 'of', 'N*T*Cqcom,msm-ext-disp-audio-codec-rx'),
                                  ('qrtr_mhi', 'mhi', 'IPCR'), ('qrtr_smd', 'rpmsg', 'IPCRTR')]:
            alias = kind + ':' + value
            self.assertEqual(alias_record(name, [alias]), {'board_' + kind + '_alias': alias})
            with self.assertRaises(ValueError):
                alias_record(name, ['pci:' + value])
        self.assertEqual(alias_record('q6_dlkm', []), {})

    def test_wrong_or_duplicate_partitions_and_late_cfg(self):
        self.check()
        for provider in self.parts['vendor_dlkm'] + self.parts['system_dlkm']:
            broken = copy.deepcopy(self.parts)
            broken['vendor_boot'].append(provider)
            with self.assertRaisesRegex(ValueError, 'misplaced'):
                self.check(broken)
        broken = copy.deepcopy(self.parts)
        broken['vendor_dlkm'].append(broken['system_dlkm'].pop())
        with self.assertRaisesRegex(ValueError, 'misplaced'):
            self.check(broken)
        broken = copy.deepcopy(self.parts)
        broken['vendor_dlkm'].reverse()
        with self.assertRaisesRegex(ValueError, 'before'):
            self.check(broken)

    def test_configuration_sources_and_dependencies(self):
        for line in self.cfg:
            with self.assertRaisesRegex(ValueError, 'config'):
                self.check(cfg=self.cfg + [line.replace('=m', '=y')])
        for name, row in self.modules.items():
            for change in ({'path': '/unrelated/' + name + '.ko'}, {'softdep': ['pre: x']},
                           {'depends': ['cfg80211']}):
                with self.assertRaisesRegex(ValueError, 'source or dependencies'):
                    self.check(modules={**self.modules, name: {**row, **change}})

    def test_interfaces_and_q6_abi(self):
        self.check()
        for symbols in self.imports.values():
            for key in sorted(symbols):
                symbols.remove(key)
                with self.assertRaises(ValueError):
                    self.check()
                symbols.add(key)
        self.exports['q6_dlkm']['msm_aud_evt_register_client'] ^= 1
        with self.assertRaisesRegex(ValueError, 'Q6'):
            self.check()

    def test_aux_lifetime_requires_new_registration(self):
        self.imports['drm_dp_aux_bus'] = hw.IMPORTS['drm_dp_aux_bus'] | {'device_register'}
        with self.assertRaisesRegex(ValueError, 'AUX'):
            self.check()
        self.check(release='6.6.144-4k-gdfe51c37f885')
