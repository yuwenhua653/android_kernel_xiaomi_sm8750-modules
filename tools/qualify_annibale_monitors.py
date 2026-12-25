#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Try additional CPUSS and memory monitors in disposable offline stages only."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

from annibale_native_dt import read_profile
from annibale_vendor_coverage import REFERENCE, verify_inventory
from audit_annibale_oss_stage import verify_files
from plan_annibale_modules import module_name, resolve
from prepare_annibale_oss_policy import extend
from stage_annibale_android import stage
from verify_annibale_modules import module_info

EXTRA = {
    'qcom_cpuss_sleep_stats_v4': set(),
    'memlat': {'qcom_scmi_client', 'cpu_phys_log_map', 'qcom_dcvs', 'qcom_pmu_lib'},
    'bwmon': {'qcom_dcvs', 'sched_walt'},
}
IMPORTS = {
    'memlat': {'qcom_get_cpucp_id', 'qcom_pmu_event_supported', 'qcom_pmu_idle_register',
               'qcom_pmu_read_all_local', 'qcom_dcvs_register_voter', 'qcom_dcvs_update_votes'},
    'bwmon': {'qcom_dcvs_register_voter', 'qcom_dcvs_update_votes', 'qcom_dcvs_hw_minmax_get'},
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def check_cpuss(nodes, active):
    matches = [path for path, props in nodes.items()
               if b'qcom,cpuss-sleep-stats-v4' in props.get('compatible', b'').split(b'\0')
               and active(nodes, path)]
    require(matches == ['/soc/cpuss-sleep-stats@17850000'] and
            nodes[matches[0]].get('reg') == bytes.fromhex('17850000 00004000'),
            'wrong CPUSS statistics window or provider')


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
                negatives += check_dcvs_cases(tree)
                checked.append((family, mode, name))
    require(len(set(checked)) == len(checked) == 32, 'incomplete monitor DT matrix')
    return {'merged_trees': len(checked), 'rejected_mutations': negatives}


def check_candidates(verification, inventory, builtins):
    require(not (set(EXTRA) | {'qcom_cpuss_sleep_stats', 'mist'}) & builtins,
            'unexpected built-in monitor')
    for name, providers in EXTRA.items():
        for rom, lists in inventory.items():
            require(name in lists['vendor_dlkm'] and name not in lists['vendor_boot'],
                    f'{rom}: unexpected placement of {name}')
        entry = verification['modules'][name]
        soft = ['pre: qcom_scmi_client'] if name == 'memlat' else []
        require(set(entry['depends']) == providers and entry['softdep'] == soft,
                'unexpected monitor dependencies: ' + name)
        info, imports = module_info(Path(entry['path']))
        require(info['name'] == [name] and info['vermagic'] == [verification['vermagic']]
                and IMPORTS.get(name, set()) <= imports.keys(), 'wrong monitor interfaces: ' + name)


def trial(root, kout, external, verification, builtins, depmod, strip, family, os4):
    path = root / 'Documentation/xiaomi' / f'annibale-spu-{family}-partitions.json'
    policy = extend(json.loads(path.read_bytes()), os4_services=os4)
    normal = resolve(verification, policy, builtins)
    for part in normal['partitions'].values():
        require(not (set(EXTRA) | {'mist', 'qcom_cpuss_sleep_stats'}).intersection(part),
                'monitor already selected or conflicting provider')
    for name, providers in EXTRA.items():
        require(providers <= set(normal['partitions']['vendor_boot']),
                'missing early monitor provider: ' + name)
        policy['roots'].append(name)
        policy['ownership'].append({'name': name, 'source': 'source-build', 'partition': 'vendor_dlkm',
                                    'reason': 'Temporary offline test of the Sun monitor graph.'})
    policy['scope'] = 'Disposable CPUSS/DCVS stage, no image and no device use'
    plan = resolve(verification, policy, builtins)
    for part, baseline in normal['partitions'].items():
        actual = plan['partitions'][part]
        require([n for n in actual if n not in EXTRA] == baseline and
                set(actual) - set(baseline) == (set(EXTRA) if part == 'vendor_dlkm' else set()),
                'unexpected changes to the normal plan: ' + part)
    with tempfile.TemporaryDirectory(prefix='annibale-monitors-') as td:
        out = Path(td) / 'stage'
        spec = Path(td) / 'policy.json'
        spec.write_text(json.dumps(policy, indent=2) + '\n')
        report = stage(kout, external, spec, out, depmod, strip)
        require(report['flashable'] is False and report['complete_device'] is False,
                'expected offline stage')
        resolved = verify_files(out, report, plan, verification['vermagic'])
        return {'family': family, 'os4_services': os4, 'count': len(resolved),
                'extra': {n: resolved[n] for n in EXTRA}}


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
    print(json.dumps({'status': 'isolated_staging_passed', 'compositions': checked,
                      'trials': trials, 'flashable': False, 'runtime_verified': False}, indent=2))


if __name__ == '__main__':
    main()
