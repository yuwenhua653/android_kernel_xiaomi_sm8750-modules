#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Rehearse optional dependencies in disposable stages. Never load modules or emit images."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

from annibale_native_dt import read_profile
from annibale_vendor_coverage import REFERENCE, verify_inventory
from audit_annibale_oss_stage import verify_files
from plan_annibale_modules import module_name, resolve
from prepare_annibale_oss_policy import extend
from stage_annibale_android import stage
from verify_annibale_modules import module_info

GROUPS = {
    'modem': ('heap_mem_ext_v01', 'msm_memshare', 'msm_sharedmem'),
    'cache': ('mpam', 'mpam_msc', 'mpam_msc_slc', 'cpu_mpam', 'platform_mpam',
              'slc_mpam', 'llcc_heuristics', 'llcc_perfmon'),
}
REASONS = {
    'modem': 'VM ownership, DMA return, modem restart and client teardown require runtime validation.',
    'cache': 'CPU partitioning and LLC policy may change on probe. Firmware rollback is unverified.',
}
ORDER = {
    'slc_mpam': ('mpam_msc_slc',),
    'cpu_mpam': ('sched_walt',),
    'llcc_perfmon': ('llcc_qcom', 'qcom_aoss'),
    'llcc_heuristics': ('llcc_qcom',),
}
ALIASES = {
    'msm_sharedmem': 'qcom,sharedmem-uio',
    'msm_memshare': 'qcom,memshare',
    'mpam': 'qcom,mpam',
    'mpam_msc': 'qcom,mpam-msc',
    'mpam_msc_slc': 'qcom,slc-mpam',
    'cpu_mpam': 'qcom,cpu-mpam',
    'platform_mpam': 'qcom,platform-mpam',
    'slc_mpam': 'qcom,mpam-slc',
    'llcc_heuristics': 'qcom,scid-heuristics',
    'llcc_perfmon': 'qcom,llcc-perfmon',
}
CLIENTS = {0: 0, 2: 0, 1: 5 << 20, 5: 16 << 20, 6: 4 << 20, 7: 1 << 20, 8: 1 << 20}


def require(valid, detail):
    if not valid:
        raise ValueError('isolated trial mismatch: ' + detail)


def cells(*args):
    return struct.pack('>' + 'I' * len(args), *args)


def resources(nodes, active):
    def find(compat):
        return [p for p, n in nodes.items()
                if compat.encode() in n.get('compatible', b'').split(b'\0') and active(nodes, p)]

    def handle(path):
        ref = nodes.get(path, {}).get('phandle', b'')
        require(len(ref) == 4 and ref not in (cells(0), cells(0xffffffff)) and active(nodes, path)
                and sum(n.get('phandle') == ref for n in nodes.values()) == 1, path)
        return ref

    paths = {}
    for name, compat in ALIASES.items():
        matches = find(compat)
        require(len(matches) == 1, name)
        paths[name] = matches[0]
    rmtfs = nodes[paths['msm_sharedmem']]
    require(rmtfs.get('reg-names') == b'rmtfs\0' and rmtfs.get('reg') == cells(0, 4 << 20)
            and rmtfs.get('qcom,client-id') == cells(1), 'RMTFS region')
    clients = find('qcom,memshare-peripheral')
    require(len(clients) == len(CLIENTS), 'memshare client count')
    for idx, size in CLIENTS.items():
        matches = [p for p in clients if nodes[p].get('qcom,client-id') == cells(idx)]
        require(len(matches) == 1 and matches[0].rsplit('/', 1)[0] == paths['msm_memshare']
                and nodes[matches[0]].get('qcom,peripheral-size') == cells(size), 'client ' + str(idx))
        if idx == 5:
            pool = nodes[matches[0]].get('memory-region')
            pools = [p for p in nodes if pool and nodes[p].get('phandle') == pool]
            require(len(pools) == 1 and handle(pools[0]) == pool
                    and nodes[pools[0]].get('size') == cells(0, size), 'QMC DMA pool')
    for offset, name in enumerate(('cpu_mpam', 'platform_mpam', 'mpam_msc_slc')):
        require(nodes[paths[name]].get('reg') == cells(0x17b6f000 + 0x400 * offset, 0x400), name)
    return paths


def check_matrix(images):
    from annibale_board import active
    from annibale_fdt import Fdt
    meta = json.loads((images / 'validation.json').read_bytes())
    checked = set()
    rejected = 0
    for family in ('tfa', 'sia'):
        for mode in ('default', 'native'):
            _, _, rows = read_profile(images, meta, family, mode)
            for base, expected in rows.items():
                item = images / (family + '-' + mode) / (base + '.dtb')
                blob = item.read_bytes()
                require(hashlib.sha256(blob).hexdigest() == expected, 'merged DT hash')
                nodes = Fdt(blob).nodes
                paths = resources(nodes, active)
                checked.add(item)
                for p, k, v in ((paths['cpu_mpam'], 'status', b'disabled\0'),
                                (paths['mpam_msc_slc'], 'reg', bytes(8)),
                                (paths['llcc_perfmon'], 'status', b'disabled\0'),
                                (paths['msm_sharedmem'], 'reg', bytes(8)),
                                (paths['msm_memshare'], 'status', b'disabled\0'),
                                (paths['platform_mpam'], 'reg', cells(0x17b6f000, 0x400))):
                    try:
                        resources({**nodes, p: {**nodes[p], k: v}}, active)
                    except ValueError:
                        rejected += 1
                    else:
                        raise ValueError('missed mutated property ' + p + '/' + k)
    require(len(checked) == 32 and rejected == 192, 'DT coverage')
    return {'checked': len(checked), 'rejected': rejected}


def trial_policy(base, group):
    policy = deepcopy(base)
    for name in GROUPS[group]:
        require(name not in policy['roots'] and name not in policy['board_requires'], name)
        policy['roots'].append(name)
        policy['ownership'].append({'name': name, 'source': 'source-build', 'partition': 'vendor_dlkm',
                                    'reason': 'Disposable offline dependency trial only.'})
        if name in ORDER:
            policy['board_requires'][name] = {'modules': list(ORDER[name]),
                                               'reason': 'Resolve board providers before this trial.'}
    return policy


def check_extension(normal, trial, group):
    added = set(GROUPS[group])
    for part, old in normal['partitions'].items():
        now = trial['partitions'][part]
        require(len(set(now)) == len(now) and
                set(now) - set(old) == (added if part == 'vendor_dlkm' else set())
                and [name for name in now if name not in added] == old, 'base layout ' + part)
    require(not any(e['before'] in added and e['after'] not in added
                    for e in trial['ordering_edges']), 'normal consumer now requires trial')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('kernel-out', 'module-stage', 'dt-images', 'devicetrees', 'depmod', 'strip'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(args.devicetrees.resolve() / 'tools'))
    dt = check_matrix(args.dt_images)
    kout = args.kernel_out.resolve()
    external = args.module_stage.resolve()
    builtins = {module_name(Path(n).stem) for n in (kout / 'modules.builtin').read_text().splitlines()}
    verified = json.loads((external / 'verification.json').read_bytes())
    inventory = verify_inventory(json.loads((root / 'configs' / REFERENCE).read_bytes()))
    for group, members in GROUPS.items():
        for name in members:
            require(all(name in parts['vendor_dlkm'] for parts in inventory.values()), name)
            meta, refs = module_info(Path(verified['modules'][name]['path']))
            require(meta['name'] == [name] and refs, name)
            if name in ALIASES:
                require('of:N*T*C' + ALIASES[name] in meta.get('alias', []), 'alias for ' + name)
    trials = []
    for family in ('tfa', 'sia'):
        path = root / 'Documentation/xiaomi' / ('annibale-spu-' + family + '-partitions.json')
        for os4 in (False, True):
            base = extend(json.loads(path.read_bytes()), os4_services=os4)
            normal = resolve(verified, base, builtins)
            for group in GROUPS:
                policy = trial_policy(base, group)
                plan = resolve(verified, policy, builtins)
                check_extension(normal, plan, group)
                with tempfile.TemporaryDirectory(prefix='annibale-isolated-') as folder:
                    spec = Path(folder) / 'trial.json'
                    spec.write_text(json.dumps(policy))
                    out = Path(folder) / 'stage'
                    report = stage(kout, external, spec, out, args.depmod.resolve(), args.strip.resolve())
                    require(not report['flashable'] and not report['complete_device'], 'unexpected output')
                    files = verify_files(out, report, plan, verified['vermagic'])
                    trials.append({'family': family, 'os4': os4, 'group': group, 'count': len(files)})
    print(json.dumps({'dt': dt, 'trials': trials, 'release': verified['release'],
                      'excluded_from_normal': GROUPS, 'limitations': REASONS,
                      'flashable': False, 'runtime_verified': False}, indent=2))


if __name__ == '__main__':
    main()
