#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check OSS partition placement and fail closed on mixed MCA sources."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from prepare_annibale_oss_policy import EARLY, MCA, PROFILE, PUMP_PATH, check_board_alias, check_oss_plan, extend
from prepare_annibale_sla_policy import extend as extend_sla


class OssPolicyTests(unittest.TestCase):
    def base(self, family):
        path = ROOT / f'Documentation/xiaomi/annibale-spu-{family}-partitions.json'
        return json.loads(path.read_text())

    def test_real_first_stage_matches_both_sound_families(self):
        stock = json.loads((ROOT / 'Documentation/xiaomi/annibale-r42-validation.json').read_text())
        first_stage = stock['hyperos_normal_boot']['first_stage']
        self.assertFalse(first_stage['failures'])
        self.assertTrue(set(EARLY).issubset(first_stage['hard_dependency_closure']))
        for family in ('tfa', 'sia'):
            base = self.base(family)
            expected = base['reference']['stock_load_sha256']['vendor_boot']
            self.assertEqual(expected, first_stage['load_list_sha256'])
            extended = extend(base)
            self.assertNotIn('oss_profile', base)
            self.assertEqual(extended['oss_profile'], PROFILE)
            owners = {item['name']: item['partition'] for item in extended['ownership']}
            for name in ('mi_cam', 'cameralog', 'cameramsger', 'hardwareinfo', 'mi_thermal_interface', 'typec_analog_acc_dlkm'):
                self.assertEqual(owners[name], 'vendor_dlkm')
            self.assertEqual(owners['sched_penalty'], 'vendor_boot')
            self.assertEqual(owners['bootinfo'], 'vendor_boot')
            self.assertTrue({'mi_cam', 'cameralog', 'cameramsger', 'sched_penalty', 'mi_thermal_interface'} <= set(extended['roots']))
            self.assertNotIn('typec_analog_acc_dlkm', extended['roots'])
            self.assertEqual(extend_sla(extended)['audio_variant'], family)
            self.assertEqual(extend(extend_sla(base))['oss_profile'], PROFILE)
            with self.assertRaisesRegex(ValueError, 'already selected'):
                extend(extended)
            base['reference']['stock_load_sha256']['vendor_dlkm'] = 'unreviewed'
            with self.assertRaisesRegex(ValueError, 'unexpected HyperOS reference'):
                extend(base)

    def test_wrong_placement_mixed_source_or_missing_bus_is_rejected(self):
        policy = extend(self.base('tfa'))
        owners = {o['name']: o['partition'] for o in policy['ownership']}
        board = {k: v['modules'] for k, v in policy['board_requires'].items()}
        modules = {n: {'path': f'/out/drivers/power/supply/mca-oss/path/{n}.ko'} for n in MCA}
        modules['sc8581'] = {'path': '/out/' + PUMP_PATH}
        dependencies = {'mi_cam': ['sched_walt'], 'lpass_cdc_dlkm': ['typec_analog_acc_dlkm'],
                        'typec_analog_acc_dlkm': ['ucsi_qti_glink'], 'hardwareinfo': ['minidump'],
                        'nxp_nci': ['smcinvoke_dlkm'], 'wcd9378_dlkm': ['sdca_registers_dlkm'],
                        'mi_thermal_interface': ['panel_event_notifier', 'mca_event', 'mca_smart_charge']}
        modules.update({name: {'depends': providers} for name, providers in dependencies.items()})
        check_oss_plan(policy, modules, owners, board)
        for name, providers in dependencies.items():
            for provider in providers:
                partial = {'depends': [dep for dep in providers if dep != provider]}
                with self.assertRaisesRegex(ValueError, f'ELF dependency on {provider}'):
                    check_oss_plan(policy, dict(modules, **{name: partial}), owners, board)
        for alternate in ('aw882xx_dlkm', 'cs35l43_dlkm', 'fs19xx_dlkm', 'tas25xx_dlkm'):
            with self.assertRaisesRegex(ValueError, 'alternative amplifier'):
                check_oss_plan(policy, modules, dict(owners, **{alternate: 'vendor_dlkm'}), board)
        with self.assertRaisesRegex(ValueError, 'vendor_dlkm ownership'):
            check_oss_plan(policy, modules, dict(owners, typec_analog_acc_dlkm='vendor_boot'), board)
        with self.assertRaisesRegex(ValueError, 'vendor_boot ownership'):
            check_oss_plan(policy, modules, dict(owners, zram='system_dlkm'), board)
        with self.assertRaisesRegex(ValueError, 'full MCA'):
            check_oss_plan(policy, dict(modules, mca_log={'path': '/out/drivers/power/supply/mca/mca_log.ko'}),
                           owners, board)
        with self.assertRaisesRegex(ValueError, 'missing OSS board supplier'):
            check_oss_plan(policy, modules, owners, dict(board, bq27z561=[]))
        with self.assertRaisesRegex(ValueError, 'charge-pump source'):
            check_oss_plan(policy, dict(modules, sc8581={'path': '/out/other/sc8581.ko'}), owners, board)
        with self.assertRaisesRegex(ValueError, 'conflicting providers'):
            check_oss_plan(policy, modules, dict(owners, sc8581_sy6541='vendor_dlkm'), board)
        with self.assertRaisesRegex(ValueError, 'conflicting providers'):
            check_oss_plan(policy, modules, owners, board, {'sc8581_sy6541'})

    def test_charge_pump_alias_must_match_the_master_node(self):
        policy = extend(self.base('sia'))
        master = 'of:N*T*Csc8585_master'
        self.assertEqual(check_board_alias(policy, 'sc8581', [master]), master)
        for wrong in ([], ['of:N*T*Csc8581'], ['of:N*T*Csc8585_slave'], ['i2c:sc8585_master']):
            with self.assertRaisesRegex(ValueError, 'staged ELF lacks board alias'):
                check_board_alias(policy, 'sc8581', wrong)


if __name__ == '__main__':
    unittest.main()
