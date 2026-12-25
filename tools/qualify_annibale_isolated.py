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
from verify_annibale_modules import module_info, sections

GROUPS = {
    't1': ('gpio_mi_t1',),
    'adsp': ('adsp_sleepmon',),
    'dmof': ('qti_dmof_scmi',),
    'modem': ('heap_mem_ext_v01', 'msm_memshare', 'msm_sharedmem'),
    'cache': ('mpam', 'mpam_msc', 'mpam_msc_slc', 'cpu_mpam', 'platform_mpam',
              'slc_mpam', 'llcc_heuristics', 'llcc_perfmon'),
}
REASONS = {
    't1': 'No electrical validation of the three output levels on probe or modem restart.',
    'adsp': 'Sleep failure policy may trigger remote recovery or a kernel panic.',
    'dmof': 'Per-CPU worker, wakeup and CPU hotplug rollback still need validation.',
    'modem': 'VM ownership, DMA return, modem restart and client teardown require runtime validation.',
    'cache': 'CPU partitioning and LLC policy may change on probe. Firmware rollback is unverified.',
}
ORDER = {
    'gpio_mi_t1': ('pinctrl_sun', 'rproc_qcom_common'),
    'adsp_sleepmon': ('qcom_q6v5_pas', 'qcom_glink_smem', 'smem'),
    'qti_dmof_scmi': ('cpu_phys_log_map', 'qcom_scmi_vendor', 'qcom_scmi_client'),
    'slc_mpam': ('mpam_msc_slc',),
    'cpu_mpam': ('sched_walt',),
    'llcc_perfmon': ('llcc_qcom', 'qcom_aoss'),
    'llcc_heuristics': ('llcc_qcom',),
}
ALIASES = {
    'gpio_mi_t1': 'mdm,mi_t1_chip',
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


# The ADSP monitor and DMOF use a platform match in .rodata, not an
# exported OF alias for the platform device. Check both the binding
# evidence and the production call sites through versioned imports.
MATCHES = {'adsp_sleepmon': 'qcom,adsp-sleepmon', 'qti_dmof_scmi': 'qcom,dmof'}
IMPORTS = {
    'adsp_sleepmon': {'rproc_get_by_phandle', 'qcom_smem_get', 'qcom_register_ssr_notifier',
                      'qcom_unregister_ssr_notifier'},
    'qti_dmof_scmi': {'get_qcom_scmi_device', 'kthread_create_on_cpu', 'wakeup_source_register'},
    'gpio_mi_t1': {'of_get_named_gpio', 'devm_gpio_request', 'qcom_register_ssr_notifier',
                   'qcom_unregister_ssr_notifier'},
}
TLMM = '/soc/pinctrl@f000000'
PINS = TLMM + '/t1_gpio_ctl'
ADSP = '/soc/remoteproc-adsp@03000000'
SCMI = '/soc/qcom,scmi'
VENDOR = SCMI + '/protocol@80'


def auxiliary(nodes, paths, active, handle):
    for path in (TLMM, PINS, PINS + '/mux', PINS + '/config', ADSP, SCMI, VENDOR):
        require(path in nodes and active(nodes, path), 'inactive provider ' + path)
    t1 = nodes[paths['gpio_mi_t1']]
    require(nodes[TLMM].get('compatible') == b'qcom,sun-tlmm\0'
            and nodes[TLMM].get('#gpio-cells') == cells(2), 'T1 TLMM')
    require(t1.get('first-gpio') == cells(46) and t1.get('gpio-count') == cells(3)
            and t1.get('pinctrl-0') == handle(PINS)
            and not {'clocks', 'clock-names'}.intersection(t1), 'T1 variant')
    pins = b'gpio46\0gpio146\0gpio147\0'
    mux, config = nodes[PINS + '/mux'], nodes[PINS + '/config']
    require(mux.get('pins') == config.get('pins') == pins and mux.get('function') == b'gpio\0'
            and config.get('drive-strength') == cells(2) and config.get('bias-disable') == b''
            and config.get('output-enable') == b''
            and not {'output-high', 'output-low', 'input-enable'}.intersection(config), 'T1 pins')
    lines = {f'mi-t1-gpio-{i}': handle(TLMM) + cells(pin, 0)
             for i, pin in enumerate((46, 146, 147), start=1)}
    require({k: v for k, v in t1.items() if k.startswith('mi-t1-gpio-')} == lines, 'T1 GPIO lines')
    require(nodes[ADSP].get('compatible') == b'qcom,sun-adsp-pas\0'
            and nodes[paths['adsp_sleepmon']].get('qcom,rproc-handle') == handle(ADSP),
            'ADSP monitor remote processor')
    require(nodes[SCMI].get('compatible') == b'arm,scmi\0'
            and nodes[VENDOR].get('reg') == cells(0x80)
            and nodes[VENDOR].get('#clock-cells') == cells(1), 'SCMI vendor protocol')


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
    for name, compat in {**ALIASES, **MATCHES}.items():
        matches = find(compat)
        require(len(matches) == 1, name)
        paths[name] = matches[0]
    auxiliary(nodes, paths, active, handle)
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
                for p, k, v in ((paths['gpio_mi_t1'], 'first-gpio', cells(47)),
                                (paths['gpio_mi_t1'], 'mi-t1-gpio-2', bytes(12)),
                                (paths['gpio_mi_t1'], 'clock-names', b't2\0'),
                                (PINS + '/config', 'output-high', b''),
                                (paths['adsp_sleepmon'], 'qcom,rproc-handle', cells(0)),
                                (ADSP, 'status', b'disabled\0'),
                                (paths['qti_dmof_scmi'], 'status', b'disabled\0'),
                                (VENDOR, 'reg', cells(0x14)),
                                (paths['cpu_mpam'], 'status', b'disabled\0'),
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
    require(len(checked) == 32 and rejected == 448, 'DT coverage')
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
            if name in IMPORTS:
                require(IMPORTS[name] <= refs.keys(), 'missing imports for ' + name)
            if name in MATCHES:
                rodata = sections(Path(verified['modules'][name]['path'])).get('.rodata', b'')
                require(MATCHES[name].encode() + b'\0' in rodata, 'platform match for ' + name)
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
