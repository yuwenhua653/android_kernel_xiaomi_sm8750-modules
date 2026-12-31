#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check OSS partition placement and fail closed on mixed MCA sources."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from annibale_services import EARLY_SERVICES, LATE_SERVICES, SERVICE_DEPS
from prepare_annibale_oss_policy import BOARD_IMPORTS, BOARD_LATE, CLOCK_PROVIDERS, MEDIA_CLOCKS, MONITORS, SUPPLIERS
from prepare_annibale_oss_policy import EARLY, MCA, PROFILE, PUMP_PATH, check_board_alias, check_oss_plan, extend
from prepare_annibale_oss_policy import check_scheduler_plan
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
            for partition, names in (('vendor_boot', EARLY_SERVICES), ('vendor_dlkm', LATE_SERVICES)):
                for name in names:
                    self.assertEqual(owners[name], partition)
                    self.assertEqual(extended['roots'].count(name), 1)
            self.assertFalse({'millet_oem_cgroup', 'dynamic_readahead'} & owners.keys())
            self.assertTrue({'mi_cam', 'cameralog', 'cameramsger', 'sched_penalty', 'mi_thermal_interface'} <= set(extended['roots']))
            self.assertNotIn('typec_analog_acc_dlkm', extended['roots'])
            self.assertEqual(extend_sla(extended)['audio_variant'], family)
            self.assertEqual(extend(extend_sla(base))['oss_profile'], PROFILE)
            with self.assertRaisesRegex(ValueError, 'already selected'):
                extend(extended)
            base['reference']['stock_load_sha256']['vendor_dlkm'] = 'unreviewed'
            with self.assertRaisesRegex(ValueError, 'unexpected HyperOS reference'):
                extend(base)

    def scheduler_modules(self):
        return {
            'sched_penalty': {'path': '/out/kernel/sched/walt/sched-penalty.ko', 'depends': [],
                              'softdep': ['post: sched-walt', 'post: msm_performance']},
            'sched_walt': {'path': '/out/kernel/sched/walt/sched-walt.ko', 'depends': ['socinfo'],
                           'softdep': ['pre: socinfo']},
            'msm_performance': {'path': '/out/drivers/soc/qcom/msm_performance.ko',
                                'depends': ['sched_walt', 'qcom_pmu_lib'], 'softdep': []},
        }

    def test_scheduler_post_is_early_without_duplicate_owner_or_root(self):
        from annibale_vendor_coverage import REFERENCE, verify_inventory
        inventory = verify_inventory(json.loads((ROOT / 'configs' / REFERENCE).read_bytes()))
        for family in ('tfa', 'sia'):
            base = self.base(family)
            for rom, parts in inventory.items():
                self.assertIn('sched_penalty', parts['vendor_boot'])
                self.assertIn('msm_performance', parts['vendor_dlkm'])
                self.assertNotIn('msm_performance', parts['vendor_boot'])
                policy = extend(base, os4_services=rom == 'hyperos4', os4_connectivity=rom == 'hyperos4')
                self.assertNotIn('msm_performance', policy['roots'])
                self.assertEqual(policy['roots'].count('sched_penalty'), 1)
                for name in ('sched_penalty', 'sched_walt', 'msm_performance', 'socinfo', 'qcom_pmu_lib'):
                    rows = [(r['partition'], r['source']) for r in policy['ownership'] if r['name'] == name]
                    self.assertEqual(rows, [('vendor_boot', 'source-build')])
                self.assertCountEqual(policy['board_requires']['sched_penalty']['modules'],
                                      ['socinfo', 'qcom_pmu_lib'])
            self.assertEqual(base, self.base(family))

    def test_reject_unreviewed_scheduler_base(self):
        for failure in ('missing', 'duplicate', 'stock', 'moved', 'root', 'perf_rule', 'penalty_rule'):
            with self.subTest(failure=failure):
                base = self.base('tfa')
                row = next(r for r in base['ownership'] if r['name'] == 'msm_performance')
                if failure == 'missing':
                    base['ownership'].remove(row)
                elif failure == 'duplicate':
                    base['ownership'].append(dict(row, name='msm-performance'))
                elif failure == 'stock':
                    row['source'] = 'stock'
                elif failure == 'moved':
                    row['partition'] = 'system_dlkm'
                elif failure == 'root':
                    base['roots'].append('msm-performance')
                else:
                    name = 'sched_penalty' if failure == 'penalty_rule' else 'msm_performance'
                    base['board_requires'][name] = {'modules': ['other']}
                with self.assertRaisesRegex(ValueError, 'base scheduler policy'):
                    extend(base)

    def test_reject_scheduler_source_dependencies_and_supplier_drift(self):
        modules = self.scheduler_modules()
        owners = dict.fromkeys((*modules, 'socinfo', 'qcom_pmu_lib'), 'vendor_boot')
        board = {'sched_penalty': ['socinfo', 'qcom_pmu_lib']}
        check_scheduler_plan(modules, owners, board, ())
        for name in owners:
            with self.assertRaisesRegex(ValueError, 'scheduler module'):
                check_scheduler_plan(modules, {**owners, name: 'vendor_dlkm'}, board, ())
            with self.assertRaisesRegex(ValueError, 'scheduler module'):
                check_scheduler_plan(modules, owners, board, {name})
        for providers in (['socinfo'], ['qcom_pmu_lib'], [*board['sched_penalty'], 'sched_walt']):
            with self.assertRaisesRegex(ValueError, 'sched_penalty board suppliers'):
                check_scheduler_plan(modules, owners, {'sched_penalty': providers}, ())
        for name, entry in modules.items():
            with self.assertRaisesRegex(ValueError, 'scheduler source'):
                check_scheduler_plan({**modules, name: dict(entry, path='/other/' + name + '.ko')}, owners, board, ())
            for provider in entry['depends']:
                partial = dict(entry, depends=[p for p in entry['depends'] if p != provider])
                with self.assertRaisesRegex(ValueError, 'scheduler dependencies'):
                    check_scheduler_plan({**modules, name: partial}, owners, board, ())
            for soft in ([], ['pre: sched-walt post: msm_performance'], entry['softdep'] * 2,
                         ['post: sched-walt'], ['post: msm_performance']):
                if soft != entry['softdep']:
                    with self.assertRaisesRegex(ValueError, 'scheduler dependencies'):
                        check_scheduler_plan({**modules, name: dict(entry, softdep=soft)}, owners, board, ())

    def test_media_clocks_move_existing_owners_in_both_references(self):
        from annibale_vendor_coverage import REFERENCE, verify_inventory
        inventory = verify_inventory(json.loads((ROOT / 'configs' / REFERENCE).read_bytes()))
        clocks = {'camcc_sun', 'cambistmclkcc_sun', 'evacc_sun', 'videocc_sun'}
        self.assertEqual(clocks, MEDIA_CLOCKS.keys())
        for family in ('tfa', 'sia'):
            base = self.base(family)
            for rom, parts in inventory.items():
                self.assertLessEqual(clocks, parts['vendor_boot'])
                policy = extend(base, os4_services=rom == 'hyperos4')
                self.assertFalse(clocks.intersection(policy['roots']))
                for name in clocks:
                    rows = [r['partition'] for r in policy['ownership'] if r['name'] == name]
                    self.assertEqual(rows, ['vendor_boot'])
                    expected = ['clk_rpmh', 'rpmh_regulator', 'gcc_sun']
                    if name == 'camcc_sun':
                        expected.append('crm_v2')
                    self.assertCountEqual(policy['board_requires'][name]['modules'], expected)
                    self.assertEqual(BOARD_IMPORTS[name], ('clk_qcom',))
            self.assertEqual(base, self.base(family))

    def test_reject_unexpected_base_media_clock_ownership(self):
        for failure in ('missing', 'duplicate', 'stock', 'moved', 'unreviewed_rule'):
            with self.subTest(failure=failure):
                base = self.base('tfa')
                row = next(r for r in base['ownership'] if r['name'] == 'camcc_sun')
                if failure == 'missing':
                    base['ownership'].remove(row)
                elif failure == 'duplicate':
                    base['ownership'].append(dict(row, name='camcc-sun'))
                elif failure == 'stock':
                    row['source'] = 'stock'
                elif failure == 'moved':
                    row['partition'] = 'system_dlkm'
                else:
                    base['board_requires']['camcc_sun'] = {'modules': ['other']}
                with self.assertRaisesRegex(ValueError, 'base media clock'):
                    extend(base)

    def test_display_keeps_early_ownership_and_requires_both_aliases(self):
        name = 'dispcc_sun'
        alias = 'of:N*T*Cqcom,sun-dispcc'
        for family in ('tfa', 'sia'):
            base = self.base(family)
            row = next(r for r in base['ownership'] if r['name'] == name)
            self.assertEqual(row['partition'], 'vendor_boot')
            for os4 in (False, True):
                policy = extend(base, os4_services=os4)
                self.assertEqual([r for r in policy['ownership'] if r['name'] == name], [row])
                self.assertEqual(policy['roots'].count(name), base['roots'].count(name))
                self.assertCountEqual(policy['board_requires'][name]['modules'],
                                      ['clk_rpmh', 'rpmh_regulator', 'gcc_sun', 'crm_v2'])
                self.assertEqual(BOARD_IMPORTS[name], ('clk_qcom',))
                self.assertEqual(check_board_alias(policy, name, [alias, alias + '_mx']), alias)
                for wrong in ([alias], [alias + '_mx'], [alias, alias + '-v2'],
                              [alias, alias + '_mxC*'], [alias + 'C*', alias + '_mx']):
                    with self.assertRaisesRegex(ValueError, 'lacks board alias'):
                        check_board_alias(policy, name, wrong)
            row['partition'] = 'vendor_dlkm'
            with self.assertRaisesRegex(ValueError, 'base media clock'):
                extend(base)

    def test_sun_v2_keeps_the_original_camera_alias_only(self):
        policy = extend(self.base('sia'))
        for stem in ('camcc', 'cambistmclkcc', 'evacc', 'videocc'):
            name = stem + '_sun'
            alias = 'of:N*T*Cqcom,sun-' + stem
            required = [alias] if stem == 'camcc' else [alias, alias + '-v2']
            self.assertEqual(check_board_alias(policy, name, required), alias)
            for missing in required:
                with self.assertRaisesRegex(ValueError, 'staged ELF lacks board alias'):
                    check_board_alias(policy, name, [s for s in required if s != missing] + [missing + 'C*'])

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
        dependencies.update(SERVICE_DEPS)
        dependencies.update(BOARD_IMPORTS)
        modules.update({name: {'depends': providers} for name, providers in dependencies.items()})
        modules.update(self.scheduler_modules())
        for name in MONITORS:
            subdir = 'dcvs/' if name in ('memlat', 'bwmon') else ''
            modules[name]['path'] = '/out/drivers/soc/qcom/' + subdir + name + '.ko'
            modules[name]['softdep'] = ['pre: qcom_scmi_client'] if name == 'memlat' else []
        check_oss_plan(policy, modules, owners, board)
        with self.assertRaisesRegex(ValueError, 'scheduler module: msm_performance'):
            check_oss_plan(policy, modules, dict(owners, msm_performance='vendor_dlkm'), board)
        for target in ('mi-cam', 'libarc4', 'unknown'):
            with self.assertRaisesRegex(ValueError, 'bootinfo: first-stage post dependency unavailable'):
                check_oss_plan(policy, dict(modules, bootinfo={'softdep': ['post: ' + target]}), owners, board)
        for name, providers in CLOCK_PROVIDERS.items():
            for misplaced in (name, 'clk_qcom', *providers):
                with self.assertRaisesRegex(ValueError, 'misplaced first-stage media clock'):
                    check_oss_plan(policy, modules, {**owners, misplaced: 'vendor_dlkm'}, board)
            for provider in providers:
                with self.assertRaisesRegex(ValueError, 'missing media clock supplier'):
                    check_oss_plan(policy, modules, owners,
                                   {**board, name: [p for p in providers if p != provider]})
        for name, providers in dependencies.items():
            for provider in providers:
                partial = {'depends': [dep for dep in providers if dep != provider]}
                with self.assertRaisesRegex(ValueError, f'ELF dependency on {provider}'):
                    check_oss_plan(policy, dict(modules, **{name: partial}), owners, board)
        for name in ('millet_oem_cgroup', 'dynamic_readahead', 'miscore', 'perfmgr', 'mca_pwm_fan',
                     'mi_perf_memory', 'rss_monitor'):
            with self.assertRaisesRegex(ValueError, 'unselected service'):
                check_oss_plan(policy, modules, dict(owners, **{name: 'vendor_boot'}), board)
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

    def test_normal_board_consumers_and_providers(self):
        for family in ('tfa', 'sia'):
            for extra in (False, True):
                policy = extend(self.base(family), os4_services=extra)
                owners = {row['name']: row['partition'] for row in policy['ownership']}
                for name in BOARD_LATE:
                    self.assertEqual(owners[name], 'vendor_dlkm')
                    self.assertEqual(policy['roots'].count(name), 1)
                for name, (supplier, _) in SUPPLIERS.items():
                    self.assertIn(supplier, policy['board_requires'][name]['modules'])
                self.assertIn('qcom_pon', policy['board_requires']['pm8941_pwrkey']['modules'])
                self.assertIn('smp2p', policy['board_requires']['qcom_q6v5_pas']['modules'])
                self.assertIn('smp2p', policy['board_requires']['smem_mailbox']['modules'])

    def test_inventory_and_sleep_providers_exclude_review_only_candidates(self):
        from prepare_annibale_oss_policy import check_service_placement
        self.assertIn('qcom_stats', SERVICE_DEPS['mi_power'])
        for family in ('tfa', 'sia'):
            for os4 in (False, True):
                policy = extend(self.base(family), os4_services=os4)
                owners = {row['name']: row['partition'] for row in policy['ownership']}
                for name in ('mi_memory', 'mi_power', 'ufs_qcom', 'qcom_stats'):
                    self.assertEqual(owners[name], 'vendor_boot')
                self.assertIn('ufs_qcom', policy['board_requires']['mi_memory']['modules'])
                check_service_placement(policy, owners)
                for name in ('cpq', 'io_monitor', 'dump_binder'):
                    self.assertNotIn(name, policy['roots'])
                    for part in ('vendor_boot', 'vendor_dlkm'):
                        with self.assertRaisesRegex(ValueError, 'unselected service'):
                            check_service_placement(policy, {**owners, name: part})
                    with self.assertRaisesRegex(ValueError, 'built-in conflict'):
                        check_service_placement(policy, owners, {name})

    def test_socd_requires_its_own_sensor_and_battery_supplier(self):
        for variant in ('tfa', 'sia'):
            for os4 in (False, True):
                policy = extend(self.base(variant), os4_services=os4)
                owner = [row['partition'] for row in policy['ownership'] if row['name'] == 'bcl_soc']
                self.assertEqual(owner, ['vendor_dlkm'])
                self.assertIn('mca_business_battery_comp', policy['board_requires']['bcl_soc']['modules'])
                alias = 'of:N*T*Cqcom,msm-bcl-soc'
                self.assertEqual(check_board_alias(policy, 'bcl_soc', [alias]), alias)
                for aliases in ([], ['of:N*T*Cqcom,pm8550-bcl-v5']):
                    with self.assertRaisesRegex(ValueError, 'staged ELF lacks board alias'):
                        check_board_alias(policy, 'bcl_soc', aliases)

    def test_rpmsg_not_interchangeable_with_qrtr_gunyah(self):
        policy = extend(self.base('tfa'))
        self.assertEqual(check_board_alias(policy, 'qrtr_smd', ['rpmsg:IPCRTR']), 'rpmsg:IPCRTR')
        for wrong in ([], ['of:N*T*Cqcom,qrtr-gunyah'], ['rpmsg:other']):
            with self.assertRaisesRegex(ValueError, 'IPCRTR'):
                check_board_alias(policy, 'qrtr_smd', wrong)

    def test_charge_pump_alias_must_match_the_master_node(self):
        policy = extend(self.base('sia'))
        master = 'of:N*T*Csc8585_master'
        self.assertEqual(check_board_alias(policy, 'sc8581', [master]), master)
        for wrong in ([], ['of:N*T*Csc8581'], ['of:N*T*Csc8585_slave'], ['i2c:sc8585_master']):
            with self.assertRaisesRegex(ValueError, 'staged ELF lacks board alias'):
                check_board_alias(policy, 'sc8581', wrong)



class ServiceTests(unittest.TestCase):
    def test_os4_service_opt_in_does_not_change_shared_plan(self):
        from prepare_annibale_oss_policy import check_service_placement
        for family in ('sia', 'tfa'):
            path = ROOT / f'Documentation/xiaomi/annibale-spu-{family}-partitions.json'
            base = json.loads(path.read_text())
            common = extend(base)
            extra = extend(base, os4_services=True)
            only = {'miscore': 'vendor_dlkm', 'dynamic_readahead': 'vendor_boot'}
            self.assertEqual(set(extra['roots']) - set(common['roots']), only.keys())
            self.assertEqual(common, extend(base))
            owners = {e['name']: e['partition'] for e in extra['ownership']}
            check_service_placement(extra, owners)
            for name in only:
                wrong = dict(owners)
                del wrong[name]
                with self.assertRaisesRegex(ValueError, 'missing'):
                    check_service_placement(extra, wrong)
                with self.assertRaisesRegex(ValueError, 'built-in'):
                    check_service_placement(extra, owners, {name})
            with self.assertRaisesRegex(ValueError, 'unselected'):
                check_service_placement(common, owners)
            with self.assertRaisesRegex(ValueError, 'invalid'):
                check_service_placement(dict(extra, os4_services='yes'), owners)

    def test_os4_reclaim_option_is_vendor_only(self):
        from stage_annibale_android import service_options
        extra = {'oss_profile': PROFILE, 'os4_services': True}
        selected = ['scene_swappiness', 'miscore']
        self.assertEqual(service_options(extra, 'vendor_dlkm', selected),
                         'options scene_swappiness os4_foreground=1\n')
        for part in ('system_dlkm', 'vendor_boot'):
            self.assertFalse(service_options(extra, part, selected))
        self.assertFalse(service_options({'oss_profile': PROFILE}, 'vendor_dlkm', selected))
        for subset in ([], selected[:1], selected[1:]):
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                service_options(extra, 'vendor_dlkm', subset)

    def test_power_limits_and_frame_policy(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'power'
            src = Path(__file__).with_name('annibale_power_services.c')
            for compiler in ('gcc', 'clang'):
                with self.subTest(compiler=compiler):
                    subprocess.run([compiler, '-std=c11', '-Wall', '-Werror', '-O2',
                                    '-I', str(ROOT / 'xiaomi/power/annibale'),
                                    str(src), '-o', str(exe)], check=True)
                    subprocess.run([exe], check=True)

    def test_millet_wire_privacy_and_memory_policy(self):
        import subprocess
        import tempfile
        millet = ROOT / 'xiaomi/millet/annibale'
        core = (millet / 'core.c').read_text()
        event = core[core.index('static void fill_event'):core.index('int millet_sendto_user(')]
        tests = (Path(__file__).with_name('millet_wire.c'),
                 ROOT / 'xiaomi/memory/annibale/tests/memory_policy_test.c')
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'event.inc').write_text(event)
            exe = Path(tmp) / 'test'
            for src in tests:
                with self.subTest(src=src.name):
                    subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Werror', '-fsanitize=undefined',
                                    '-fno-sanitize-recover=all', '-I', tmp, '-I', str(millet),
                                    str(src), '-o', str(exe)], check=True)
                    subprocess.run([exe], check=True)

    def test_qualification_rejects_missing_export_import_or_wrong_elf(self):
        from unittest.mock import patch
        import annibale_services as services

        stage = Path('/out/modules-test')
        modules = {name: {'path': str(stage / group / (name + '.ko')),
                          'depends': list(SERVICE_DEPS.get(name, ()))}
                   for group, names in services.SERVICE_GROUPS.items() for name in names}
        provided = {name: table.copy() for name, table in services.SERVICE_ABI.items()}
        imported = {name: dict.fromkeys(names) for name, names in services.SERVICE_IMPORTS.items()}
        params = {name: {'permission': 0o644}
                  for name in ('vm_swappiness', 'kswapd_vm_swappiness', 'os4_foreground')}
        with patch.object(services, 'exports', lambda path: provided[path.stem]), \
             patch.object(services, 'module_info', lambda path: ({}, imported[path.stem])), \
             patch.object(services, 'module_parameters', lambda path: params):
            services.verify_services(stage, modules)
            for name, item in modules.items():
                with self.assertRaisesRegex(ValueError, 'expected source module'):
                    services.verify_services(stage, dict(modules, **{name: dict(item, path='/wrong.ko')}))
            for table in provided.values():
                for symbol in table:
                    table[symbol] ^= 1
                    with self.assertRaisesRegex(ValueError, 'incompatible export'):
                        services.verify_services(stage, modules)
                    table[symbol] ^= 1
            for table in imported.values():
                for symbol in list(table):
                    del table[symbol]
                    with self.assertRaisesRegex(ValueError, 'missing interfaces'):
                        services.verify_services(stage, modules)
                    table[symbol] = None
            imported['mibbr']['register_kprobe'] = None
            with self.assertRaisesRegex(ValueError, 'private symbol'):
                services.verify_services(stage, modules)
            del imported['mibbr']['register_kprobe']
            params['vm_swappiness']['permission'] = 0o666
            with self.assertRaisesRegex(ValueError, 'unsafe control'):
                services.verify_services(stage, modules)

    def test_shared_and_os4_reclaim_boundaries(self):
        import subprocess
        import tempfile
        src = ROOT / 'xiaomi/reclaim/annibale'
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include "scene_policy.h"
int main(void)
{
    assert(10 * SCENE_THRESHOLD_UNIT == 25600);
    assert(!scene_prefer_file(false, "app", "com.miui.home", 0));
    assert(!scene_prefer_file(true, "swapon01", "com.miui.home", 0));
    assert(!scene_prefer_file(true, "app", "other", -100));
    assert(scene_prefer_file(true, "app", "com.miui.home", -100));
    assert(scene_prefer_file(true, "app", "other", 0));
    for (int w = 0; w <= SCENE_MAX; ++w) {
        int k = SCENE_MAX - w;
        assert(!scene_value(25599, 25600, true, k, w, false, 0));
        assert(!scene_value(25599, 25600, false, k, w, false, 0));
        assert(scene_value(25600, 25600, true, k, w, true, 51201) == k);
        assert(scene_value(25600, 25600, false, k, w, true, 51200) == w);
        assert(scene_value(25600, 25600, false, k, w, false, 51201) == w);
        assert(!scene_value(25600, 25600, false, k, w, true, 51201));
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'scene'
            for compiler in ('gcc', 'clang'):
                with self.subTest(compiler=compiler):
                    subprocess.run([compiler, '-std=c11', '-O2', '-Wall', '-Werror', '-I', str(src),
                                    '-x', 'c', '-', '-o', str(exe)], text=True, input=code, check=True)
                    subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
