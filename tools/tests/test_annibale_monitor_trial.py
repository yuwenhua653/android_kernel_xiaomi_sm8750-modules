# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qualify_annibale_monitors as monitors
from prepare_annibale_oss_policy import MONITOR_CONFIG, PROFILE, check_monitor_config, check_monitor_plan


class MonitorTrialTests(unittest.TestCase):
    def test_cpuss_window_and_enabled_instance(self):
        key = '/soc/cpuss-sleep-stats@17850000'
        node = {'reg': bytes.fromhex('17850000 00004000'), 'compatible': b'qcom,cpuss-sleep-stats-v4\0'}
        monitors.check_cpuss({key: node}, lambda *_: True)
        for bad in ({}, {key: node, 'other': node}, {key: dict(node, reg=bytes(8))},
                    {key: dict(node, compatible=b'qcom,cpuss-sleep-stats-v3\0')}):
            with self.assertRaisesRegex(ValueError, 'CPUSS'):
                monitors.check_cpuss(bad, lambda *_: True)
        with self.assertRaisesRegex(ValueError, 'CPUSS'):
            monitors.check_cpuss({key: node}, lambda *_: False)

    def test_reject_stale_or_conflicting_candidates(self):
        entries = {name: {'depends': sorted(providers), 'path': name + '.ko',
                          'softdep': ['pre: qcom_scmi_client'] if name == 'memlat' else []}
                   for name, providers in monitors.MONITORS.items()}
        roms = {rom: {'vendor_boot': set(), 'vendor_dlkm': set(entries)} for rom in ('aosp', 'hyperos4')}
        report = {'modules': entries, 'vermagic': 'test'}

        def check(builtins=()):
            monitors.check_candidates(report, roms, set(builtins))

        def elf(path):
            entry = entries[path.stem]
            return {'name': [path.stem], 'vermagic': ['test'], 'softdep': entry['softdep'],
                    'depends': [','.join(entry['depends'])]}, dict.fromkeys(monitors.IMPORTS[path.stem])

        def sections(path):
            return {'.rodata': b'\0'.join(monitors.MATCHES[path.stem]), '.data': monitors.COUNTER_TABLE}

        with patch.object(monitors, 'module_info', elf), patch.object(monitors, 'sections', sections):
            check()
            for name in ('mist', 'qcom_cpuss_sleep_stats', 'memlat'):
                with self.assertRaisesRegex(ValueError, 'built-in'):
                    check([name])
            report['vermagic'] = 'other'
            with self.assertRaisesRegex(ValueError, 'interfaces'):
                check()
            report['vermagic'] = 'test'
            roms['aosp']['vendor_boot'].add('memlat')
            with self.assertRaisesRegex(ValueError, 'placement'):
                check()
            roms['aosp']['vendor_boot'].clear()
            entries['bwmon']['depends'].append('mist')
            with self.assertRaisesRegex(ValueError, 'dependencies'):
                check()
            entries['bwmon']['depends'].pop()
            entries['memlat']['softdep'].clear()
            with self.assertRaisesRegex(ValueError, 'dependencies'):
                check()

    def test_cpuss_counter_faults_and_dt_mutations(self):
        name = 'qcom_cpuss_sleep_stats_v4'
        node = {'reg': monitors.CPUSS_REG, 'compatible': b'qcom,cpuss-sleep-stats-v4\0'}
        tree = {monitors.CPUSS_PATH: node}

        def active(nodes, key):
            return nodes[key].get('status') != b'disabled\0'

        self.assertEqual(monitors.check_cpuss_cases(tree, active), 3)
        self.assertEqual(tree[monitors.CPUSS_PATH], node)
        with self.assertRaisesRegex(ValueError, 'CPUSS'):
            monitors.check_cpuss({**tree, '/old': {'compatible': b'qcom,cpuss-sleep-stats-v3\0'}}, active)
        elf = ({'name': [name], 'vermagic': ['test'], 'depends': ['']}, dict.fromkeys(monitors.IMPORTS[name]))
        parts = {'.data': monitors.COUNTER_TABLE, '.rodata': node['compatible']}
        with patch.object(monitors, 'module_info', return_value=elf), patch.object(
                monitors, 'sections', return_value=parts):
            monitors.check_monitor_elf(name, Path('test.ko'), 'test')
            for offset in (8, 12, 128, 152, 232):
                fake = bytearray(monitors.COUNTER_TABLE)
                fake[offset] ^= 1
                parts['.data'] = bytes(fake)
                with self.assertRaisesRegex(ValueError, 'counter layout'):
                    monitors.check_monitor_elf(name, Path('test.ko'), 'test')
            parts['.data'] = monitors.COUNTER_TABLE
            parts['.rodata'] = b'qcom,cpuss-sleep-stats-v3\0'
            with self.assertRaisesRegex(ValueError, 'linked monitor compatible'):
                monitors.check_monitor_elf(name, Path('test.ko'), 'test')

    def test_required_configuration_only_for_oss(self):
        policy = {'oss_profile': PROFILE}
        lines = ['CONFIG_' + key + '=m' for key in MONITOR_CONFIG]
        check_monitor_config({}, '')
        check_monitor_config({'spu_profile': 'annibale-sun-spss'}, '')
        check_monitor_config(policy, '\n'.join(lines))
        for key in lines:
            for change in ('', key[:-1] + 'y', key + '\n' + key):
                with self.assertRaisesRegex(ValueError, 'modular monitor'):
                    check_monitor_config(policy, '\n'.join(change if row == key else row for row in lines))
        with self.assertRaisesRegex(ValueError, 'legacy CPUSS'):
            check_monitor_config(policy, '\n'.join(lines + ['CONFIG_QCOM_CPUSS_SLEEP_STATS=y']))

    def test_normal_monitor_plan_requires_early_sources_and_unmixed_graph(self):
        entries = {}
        owners = {}
        for name, providers in monitors.MONITORS.items():
            folder = 'dcvs/' if name in ('bwmon', 'memlat') else ''
            entries[name] = {'path': '/out/drivers/soc/qcom/' + folder + name + '.ko',
                             'depends': providers, 'softdep': ['pre: qcom_scmi_client'] if name == 'memlat' else []}
            owners.update(dict.fromkeys(providers, 'vendor_boot'))
            owners[name] = 'vendor_dlkm'
        check_monitor_plan(entries, owners, set())
        for name in monitors.MONITOR_CONFLICTS:
            with self.assertRaisesRegex(ValueError, 'conflicting monitor provider'):
                check_monitor_plan(entries, {**owners, name: 'vendor_dlkm'}, set())
            with self.assertRaisesRegex(ValueError, 'conflicting monitor provider'):
                check_monitor_plan(entries, owners, {name})
        for name in ('qcom_dcvs', 'qcom_pmu_lib', 'qcom_scmi_client', 'sched_walt', 'cpu_phys_log_map'):
            with self.assertRaisesRegex(ValueError, 'provider placement'):
                check_monitor_plan(entries, {**owners, name: 'vendor_dlkm'}, set())
        for name in monitors.MONITORS:
            with self.assertRaisesRegex(ValueError, 'monitor source'):
                check_monitor_plan({**entries, name: {**entries[name], 'path': '/wrong/' + name + '.ko'}},
                                   owners, set())
            with self.assertRaisesRegex(ValueError, 'monitor dependencies'):
                check_monitor_plan({**entries, name: {**entries[name], 'softdep': ['pre: mist']}}, owners, set())
            with self.assertRaisesRegex(ValueError, 'monitor dependencies'):
                check_monitor_plan({**entries, name: {**entries[name], 'depends': ['mist']}}, owners, set())

    def test_normal_monitor_plan_requires_unique_terminal_nodes(self):
        parts = {'vendor_dlkm': list(monitors.MONITORS), 'vendor_boot': sorted(
            {p for providers in monitors.MONITORS.values() for p in providers}), 'system_dlkm': []}
        plan = {'partitions': parts, 'roots': list(monitors.MONITORS), 'ordering_edges': []}
        monitors.check_graph(plan)
        with self.assertRaisesRegex(ValueError, 'missing'):
            monitors.check_graph({**plan, 'roots': []})
        with self.assertRaisesRegex(ValueError, 'consumer'):
            monitors.check_graph({**plan, 'ordering_edges': [{'before': 'memlat', 'after': 'bwmon'}]})
        with self.assertRaisesRegex(ValueError, 'early monitor provider'):
            monitors.check_graph({**plan, 'partitions': {**parts, 'vendor_boot': []}})
        for name in monitors.MONITORS:
            with self.assertRaisesRegex(ValueError, 'duplicated'):
                monitors.check_graph({**plan, 'partitions': {**parts, 'system_dlkm': [name]}})
