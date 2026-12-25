#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify CPUSS and DCVS monitors across the normal four offline OSS plans."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

from annibale_monitor_inputs import check_pmu, check_pmu_cases, check_probe_config, check_probe_order
from annibale_native_dt import read_profile
from annibale_vendor_coverage import REFERENCE, verify_inventory
from audit_annibale_oss_stage import verify_files
from plan_annibale_modules import module_name, resolve
from prepare_annibale_oss_policy import MONITOR_CONFLICTS, MONITORS, check_monitor_config, extend
from stage_annibale_android import stage
from verify_annibale_modules import module_info, sections

IMPORTS = {
    'qcom_cpuss_sleep_stats_v4': {'devm_platform_get_and_ioremap_resource'},
    'memlat': {'qcom_get_cpucp_id', 'qcom_pmu_event_supported', 'qcom_pmu_idle_register',
               'qcom_pmu_read_all_local', 'qcom_dcvs_register_voter', 'qcom_dcvs_update_votes',
               'get_qcom_scmi_device'},
    'bwmon': {'qcom_dcvs_register_voter', 'qcom_dcvs_update_votes', 'qcom_dcvs_hw_minmax_get'},
}
MATCHES = {
    'qcom_cpuss_sleep_stats_v4': {b'qcom,cpuss-sleep-stats-v4'},
    'memlat': {b'qcom,memlat', b'qcom,memlat-grp', b'qcom,memlat-mon'},
    'bwmon': {b'qcom,bwmon4'},
}
CPUSS_PATH = '/soc/cpuss-sleep-stats@17850000'
CPUSS_REG = bytes.fromhex('17850000 00004000')
# ARM64 struct regs_config in qcom_cpuss_sleep_stats_v4.c. Check the actual
# linked table, including the high-word spacing for each 64-bit counter.
COUNTERS = (
    (0x1220, b'CL0_CL5_Count', 0), (0x1224, b'CL1_CL5_Count', 0), (0x1018, b'SS3_Count', 0),
    (0x1320, b'CL0_CL5_Residency', 16), (0x1324, b'CL1_CL5_Residency', 16),
    (0x1118, b'SS3_Residency', 4),
)
COUNTER_TABLE = b''.join(struct.pack('<8xI18s2xI4x', *fields) for fields in COUNTERS)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def check_cpuss(nodes, active):
    matches = [path for path, props in nodes.items()
               if any(c.startswith(b'qcom,cpuss-sleep-stats') for c in
                      props.get('compatible', b'').split(b'\0')) and active(nodes, path)]
    require(matches == [CPUSS_PATH] and nodes[CPUSS_PATH].get('reg') == CPUSS_REG
            and nodes[CPUSS_PATH].get('compatible') == b'qcom,cpuss-sleep-stats-v4\0',
            'wrong CPUSS statistics window or provider')


def check_cpuss_cases(nodes, active):
    for key, value in (('status', b'disabled\0'), ('reg', bytes(8)),
                       ('compatible', b'qcom,cpuss-sleep-stats-v3\0')):
        changed = {**nodes, CPUSS_PATH: {**nodes[CPUSS_PATH], key: value}}
        try:
            check_cpuss(changed, active)
        except ValueError:
            continue
        raise AssertionError('accepted invalid CPUSS ' + key)
    return 3


def check_trees(root):
    from annibale_board import active, check_inventory
    from annibale_dcvs import check_dcvs
    from annibale_dcvs_cases import check_dcvs_cases
    from annibale_fdt import Fdt

    report = json.loads((root / 'validation.json').read_bytes())
    checked = []
    negatives = 0
    for family in ('tfa', 'sia'):
        for mode in ('default', 'native'):
            _, _, rows = read_profile(root, report, family, mode)
            for name, expected in rows.items():
                blob = (root / (family + '-' + mode) / (name + '.dtb')).read_bytes()
                require(hashlib.sha256(blob).hexdigest() == expected, 'modified merged DTB')
                tree = Fdt(blob)
                check_inventory(tree)
                check_cpuss(tree.nodes, active)
                check_dcvs(tree)
                check_pmu(tree.nodes, active)
                negatives += check_pmu_cases(tree.nodes, active)
                negatives += check_cpuss_cases(tree.nodes, active) + check_dcvs_cases(tree)
                checked.append((family, mode, name))
    require(len(set(checked)) == len(checked) == 32, 'incomplete monitor DT matrix')
    require(negatives >= 28 * len(checked), 'incomplete monitor negative cases')
    return {'merged_trees': len(checked), 'rejected_mutations': negatives}


def check_monitor_elf(name, path, magic):
    info, imports = module_info(path)
    deps = [module_name(d) for line in info.get('depends', ()) for d in line.split(',') if d]
    soft = ['pre: qcom_scmi_client'] if name == 'memlat' else []
    require(info['name'] == [name] and info['vermagic'] == [magic]
            and sorted(deps) == sorted(MONITORS[name]) and info.get('softdep', []) == soft
            and IMPORTS[name] <= imports.keys(), 'wrong monitor interfaces: ' + name)
    parts = sections(path)
    # Callback parameters can exist without a parmtype entry.
    require(not parts.get('__param') and not info.get('parmtype'),
            'unexpected monitor module parameters: ' + name)
    # The three drivers use OF match tables without MODULE_DEVICE_TABLE.
    require(MATCHES[name] <= set(parts.get('.rodata', b'').split(b'\0')),
            'missing linked monitor compatible: ' + name)
    if name == 'qcom_cpuss_sleep_stats_v4':
        require(parts.get('.data', b'').count(COUNTER_TABLE) == 1, 'wrong CPUSS v4 counter layout')


def check_candidates(verification, inventory, builtins):
    require(not (MONITORS.keys() | MONITOR_CONFLICTS) & builtins, 'unexpected built-in monitor')
    require(set(inventory) == {'aosp', 'hyperos4'}, 'missing monitor ROM inventory')
    for name, providers in MONITORS.items():
        for rom, lists in inventory.items():
            require(name in lists['vendor_dlkm'] and name not in lists['vendor_boot'],
                    f'{rom}: unexpected placement of {name}')
        entry = verification['modules'][name]
        soft = ['pre: qcom_scmi_client'] if name == 'memlat' else []
        require(sorted(entry['depends']) == sorted(providers) and entry['softdep'] == soft,
                'unexpected monitor dependencies: ' + name)
        check_monitor_elf(name, Path(entry['path']), verification['vermagic'])


def check_graph(plan):
    early = set(plan['partitions']['vendor_boot'])
    late = plan['partitions']['vendor_dlkm']
    selected = [n for names in plan['partitions'].values() for n in names]
    require(not MONITOR_CONFLICTS.intersection(selected), 'conflicting monitor provider')
    for name, providers in MONITORS.items():
        require(plan['roots'].count(name) == late.count(name) == selected.count(name) == 1,
                'monitor missing, duplicated or misplaced: ' + name)
        require(set(providers) <= early, 'missing early monitor provider: ' + name)
    # The deterministic load order is unaffected by adding terminal nodes.
    # No prior consumer may start relying on a newly selected monitor.
    require(not any(e['before'] in MONITORS for e in plan['ordering_edges']),
            'unexpected consumer of a monitor')
    check_probe_order(plan)


def trial(root, kout, external, verification, builtins, depmod, strip, family, os4):
    path = root / 'Documentation/xiaomi' / f'annibale-spu-{family}-partitions.json'
    policy = extend(json.loads(path.read_bytes()), os4_services=os4)
    config = (kout / '.config').read_text()
    check_monitor_config(policy, config)
    check_probe_config(config)
    plan = resolve(verification, policy, builtins)
    check_graph(plan)
    with tempfile.TemporaryDirectory(prefix='annibale-monitors-') as td:
        out = Path(td) / 'stage'
        spec = Path(td) / 'policy.json'
        spec.write_text(json.dumps(policy, indent=2) + '\n')
        report = stage(kout, external, spec, out, depmod, strip)
        require(report['flashable'] is False and report['complete_device'] is False,
                'expected offline stage')
        resolved = verify_files(out, report, plan, verification['vermagic'])
        for entry in plan['entries']:
            if entry['name'] in MONITORS:
                check_monitor_elf(entry['name'], out / entry['destination'], verification['vermagic'])
        return {'family': family, 'os4_services': os4, 'count': len(resolved),
                'monitors': {n: resolved[n] for n in MONITORS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel-out', 'module-stage', 'devicetrees', 'dt-images', 'depmod', 'strip'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(args.devicetrees.resolve() / 'tools'))
    checked = check_trees(args.dt_images)
    ext = args.module_stage.resolve()
    kout = args.kernel_out.resolve()
    verification = json.loads((ext / 'verification.json').read_bytes())
    inventory = verify_inventory(json.loads((root / 'configs' / REFERENCE).read_bytes()))
    builtins = {module_name(Path(line).stem) for line in (kout / 'modules.builtin').read_text().splitlines()}
    check_candidates(verification, inventory, builtins)
    trials = [trial(root, kout, ext, verification, builtins, args.depmod.absolute(),
                    args.strip.absolute(), family, os4)
              for family in ('tfa', 'sia') for os4 in (False, True)]
    print(json.dumps({'status': 'normal_offline_staging_passed', 'compositions': checked,
                      'trials': trials, 'flashable': False, 'runtime_verified': False}, indent=2))


if __name__ == '__main__':
    main()
