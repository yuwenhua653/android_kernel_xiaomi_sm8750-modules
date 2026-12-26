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

from annibale_aux_inventory import BINDINGS, check_aux, check_aux_aliases, check_aux_rejections
from annibale_diagnostic_inventory import EXPECTED, IDENTITIES, check_diagnostics, check_diagnostic_rejections
from annibale_native_dt import read_profile
from annibale_of_tables import table_symbols
import annibale_trace_endpoints as endpoints
from annibale_qce_inventory import check_qce, check_qce_rejections
from annibale_trace_inventory import STATIC, check_trace, check_trace_driver_ids, check_trace_rejections
from annibale_vendor_coverage import REFERENCE, verify_inventory
from audit_annibale_oss_stage import verify_files
from plan_annibale_modules import PARTITIONS, module_name, resolve
from prepare_annibale_oss_policy import extend
from stage_annibale_android import TrialStripCache, stage
from verify_annibale_modules import module_info, sections, verify

EARLY_TRIAL = frozenset(('clk_dummy', 'dcc_v2'))
TRACE = ('clk_scmi', 'coresight', 'coresight_csr', 'coresight_funnel',
         'coresight_replicator', 'coresight_tpdm')
PMIC = ('pmic_glink_debug', 'qcom_i2c_pmic')
GROUPS = {
    't1': ('gpio_mi_t1',),
    'dmof': ('qti_dmof_scmi',),
    'modem': ('heap_mem_ext_v01', 'msm_memshare', 'msm_sharedmem'),
    'cache': ('mpam', 'mpam_msc', 'mpam_msc_slc', 'cpu_mpam', 'platform_mpam',
              'slc_mpam', 'llcc_heuristics'),
    'trace': TRACE,
    'trace_endpoints': TRACE + ('stm_core', 'usb_f_qdss') + endpoints.ENDPOINT_MODULES,
    'vm': ('gh_tlmm_vm_mem_access',),
    'pmic': PMIC,
    'pmic_logs': ('qti_battery_debug', 'charger_ulog_glink'),
    # The second SPMI supply refers to a child of the PMIC GLINK client.
    'spmi': PMIC + ('spmi_pmic_arb_debug',),
    'cpucp': ('cpucp_log',),
    'sleep': ('sys_pm_vx',),
    'ipc': ('glink_probe', 'rdbg'),
    'vm_logs': ('gh_panic_notifier', 'dmesg_dumper'),
    'vm_affinity': ('gh_rm_booster',),
    'dump': ('dcc_v2', 'mi_trace', 'dump_display'),
    'clocks': ('clk_dummy', 'debugcc_sun'),
    'gpu_dump': ('gpu_dump_skip_cdev',),
    'pmsg': ('bootmonitor',),
    'iommu_inventory': ('qcom_iommu_debug',),
    'tz_inventory': ('tz_log_dlkm',),
    'qce': ('sps_drv', 'qce50_dlkm', 'qcedev_mod_dlkm'),
}
REASONS = {
    't1': 'No electrical validation of the three output levels on probe or modem restart.',
    'dmof': 'Real-time workers, CPU hotplug and firmware rollback still need device tests.',
    'modem': 'VM ownership, DMA return, modem restart and client teardown require runtime validation.',
    'cache': 'CPU partitioning and LLC policy may change on probe. Firmware rollback is unverified.',
    'trace': 'A matching PrimeCell ID does not prove clock availability or authorize hardware tracing.',
    'vm': 'DT pin assignments do not establish VM ownership or a successful handoff.',
    'pmic': 'The ADSP log channel and its auxiliary buses have not been probed.',
    'spmi': 'Fuse state and the two live bus providers are unknown.',
    'qce': 'Only the platform resources and module dependencies are checked. No device operations.',
    'trace_endpoints': 'Resource and graph inventory only. Trace routing and firmware access untested.',
    'pmic_logs': 'Log clients share an ADSP channel. Firmware behavior and power impact are unknown.',
    'cpucp': 'The three mailbox endpoints have no runtime logs or traffic validation.',
    'sleep': 'QMP transactions and suspend behavior are not exercised.',
    'ipc': 'No children on the GLINK probe node. SMP2P remote handshakes remain untested.',
    'vm_logs': 'Shared buffers, VM ownership, panic notifications and teardown are not exercised.',
    'vm_affinity': 'The driver may change vCPU affinity. Keep separate from the VM log clients.',
    'dump': 'Probe can initialize SRAM, reserved memory and trace hooks.',
    'clocks': 'The gxclkctl provider lacks #clock-cells. Do not infer a usable clock from its phandle.',
    'gpu_dump': 'The cooling device may update persistent SDAM and IMEM state. Never loaded here.',
    'pmsg': 'Only match the boot monitor binding and prerequisite. No log content read.',
    'iommu_inventory': 'Identity and install plan only. No test, domain operation or device access.',
    'tz_inventory': 'Identity and install plan only. No firmware or buffer access.',
}


def placement(name):
    return 'vendor_boot' if name in EARLY_TRIAL else 'vendor_dlkm'


ORDER = {
    'gpio_mi_t1': ('pinctrl_sun', 'rproc_qcom_common'),
    'qti_dmof_scmi': ('cpu_phys_log_map', 'qcom_scmi_vendor', 'qcom_scmi_client'),
    'slc_mpam': ('mpam_msc_slc',),
    'cpu_mpam': ('sched_walt',),
    'llcc_heuristics': ('llcc_qcom',),
    'clk_scmi': ('qcom_cpucp',),
    'coresight_csr': ('qcom_aoss',),
    'coresight_funnel': ('qcom_aoss', 'clk_scmi'),
    'coresight_replicator': ('qcom_aoss', 'clk_scmi'),
    'coresight_tpdm': ('qcom_aoss', 'clk_scmi'),
    'gh_tlmm_vm_mem_access': ('pinctrl_sun',),
    'pmic_glink_debug': ('qcom_glink_smem', 'qcom_q6v5_pas', 'spmi_pmic_arb', 'qcom_spmi_pmic'),
    'spmi_pmic_arb_debug': ('spmi_pmic_arb', 'qcom_spmi_pmic', 'qcom_aoss', 'pmic_glink_debug'),
    'qcedev_mod_dlkm': ('arm_smmu', 'qnoc_sun'),
    'qcom_i2c_pmic': ('pmic_glink_debug',),
    'qti_battery_debug': ('qcom_glink_smem', 'qcom_q6v5_pas'),
    'charger_ulog_glink': ('qcom_glink_smem', 'qcom_q6v5_pas'),
    'cpucp_log': ('qcom_cpucp', 'qcom_scmi_vendor'),
    'rdbg': ('smp2p',),
    'qcom_iommu_debug': ('arm_smmu',),
    'gpu_dump_skip_cdev': ('spmi_pmic_arb', 'qcom_spmi_pmic', 'nvmem_qcom_spmi_sdam'),
    'debugcc_sun': ('clk_rpmh', 'cambistmclkcc_sun', 'camcc_sun', 'dispcc_sun',
                    'evacc_sun', 'gcc_sun', 'gpucc_sun', 'tcsrcc_sun', 'videocc_sun'),
    'coresight_tmc': ('arm_smmu', 'qcom_aoss', 'clk_scmi'),
    'coresight_cti': ('pinctrl_sun', 'qcom_aoss', 'clk_scmi'),
    'coresight_tgu': ('qcom_aoss',),
    'coresight_uetm': ('qcom_scmi_vendor',),
    'coresight_tmc_sec': ('qcom_aoss', 'coresight_tmc'),
    'coresight_tpda': ('qcom_aoss', 'clk_scmi'),
    'coresight_trace_noc': ('qcom_aoss',),
    'coresight_stm': ('qcom_aoss', 'clk_scmi'),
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
    'clk_scmi': {'scmi_driver_register', 'devm_of_clk_add_hw_provider'},
    'coresight': {'of_graph_get_next_endpoint', 'of_graph_get_remote_endpoint'},
    'coresight_csr': {'coresight_register', 'coresight_unregister'},
    'sps_drv': {'platform_get_resource_byname', 'of_match_device'},
    'gpu_dump_skip_cdev': {'devm_thermal_of_cooling_device_register', 'devm_nvmem_cell_get',
                           '__devm_add_action', 'of_address_to_resource', 'mutex_lock', 'mutex_unlock',
                           'of_device_is_available', 'nvmem_cell_write', 'of_iomap', 'iounmap'},
    'qce50_dlkm': {'sps_register_event', 'sps_connect', 'sps_disconnect'},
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


# Keep OF aliases separate from the single-node bindings in resources().
# Multiple instances, platform-only matches and AMBA devices coexist.
AMBA_ALIASES = {
    'coresight_funnel': ('amba:d???BB908', 'amba:d???BB9EB'),
    'coresight_replicator': ('amba:d???BB909', 'amba:d???BB9EC'),
    'coresight_tpdm': ('amba:d???[37BF]B968',),
}
PLATFORM_ONLY = {
    'coresight_csr': ('qcom,coresight-csr',), 'sps_drv': ('qcom,msm-sps-4k',),
    'qti_dmof_scmi': ('qcom,dmof',),
    **{'coresight_' + kind: matches for kind, matches in endpoints.INTERNAL.items()},
    **{name: (BINDINGS[name][1],) for name in ('qti_battery_debug', 'charger_ulog_glink', 'qcom_i2c_pmic')},
    **{name: tuple(matches) for name, matches in EXPECTED.items()},
}


def check_extra_aliases(name, aliases):
    if name in IDENTITIES:
        require(not aliases, 'unexpected exported alias for ' + name)
        return
    if name in endpoints.ALIASES:
        endpoints.check_endpoint_aliases(name, aliases)
        return
    if name in BINDINGS:
        check_aux_aliases(name, aliases)
        return
    if name in AMBA_ALIASES:
        kinds = [c.decode() for c, kind in STATIC.items() if name == 'coresight_' + kind]
    elif name == 'qcedev_mod_dlkm':
        kinds = ['qcom,qcedev', 'qcom,qcedev,context-bank']
    else:
        return
    expected = ['of:N*T*C' + c + tail for c in kinds for tail in ('', 'C*')]
    expected.extend(AMBA_ALIASES.get(name, ()))
    require(sorted(aliases) == sorted(expected), 'alias set for ' + name)


def check_matrix(images):
    from annibale_board import active
    from annibale_fdt import Fdt
    meta = json.loads((images / 'validation.json').read_bytes())
    checked = set()
    rejected = 0
    inventories = {}
    checks = (('trace', check_trace, check_trace_rejections),
              ('endpoints', endpoints.check_endpoints, endpoints.check_endpoint_rejections),
              ('aux', check_aux, check_aux_rejections),
              ('diagnostics', check_diagnostics, check_diagnostic_rejections),
              ('qce', check_qce, check_qce_rejections))
    faults = {name: 0 for name, _, _ in checks}
    for family in ('tfa', 'sia'):
        for mode in ('default', 'native'):
            _, _, rows = read_profile(images, meta, family, mode)
            for base, expected in rows.items():
                item = images / (family + '-' + mode) / (base + '.dtb')
                blob = item.read_bytes()
                require(hashlib.sha256(blob).hexdigest() == expected, 'merged DT hash')
                nodes = Fdt(blob).nodes
                paths = resources(nodes, active)
                for name, check, reject in checks:
                    current = check(nodes)
                    require(current == inventories.setdefault(name, current), 'DT drift in ' + name)
                    faults[name] += reject(nodes)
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
    return {'checked': len(checked), 'rejected': rejected + sum(faults.values()),
            'rejections': {'base': rejected, **faults}, 'inventory': inventories}


def trial_policy(base, group):
    policy = deepcopy(base)
    for name in GROUPS[group]:
        require(name not in policy['roots'] and name not in policy['board_requires'], name)
        policy['roots'].append(name)
        policy['ownership'].append({'name': name, 'source': 'source-build', 'partition': placement(name),
                                    'reason': 'Disposable offline dependency trial only.'})
        if name in ORDER:
            policy['board_requires'][name] = {'modules': list(ORDER[name]),
                                               'reason': 'Resolve board providers before this trial.'}
    return policy


def check_extension(normal, trial, group):
    added = set(GROUPS[group])
    require(normal['partitions'].keys() == trial['partitions'].keys(), 'partition set')
    for part, old in normal['partitions'].items():
        now = trial['partitions'][part]
        require(not added.intersection(old) and len(set(now)) == len(now) and
                set(now) - set(old) == {n for n in added if placement(n) == part}
                and [name for name in now if name not in added] == old, 'base layout ' + part)
    sequence = [name for part in PARTITIONS for name in trial['partitions'].get(part, ())]
    position = {name: index for index, name in enumerate(sequence)}
    require(len(sequence) == len(position) and added <= position.keys(), 'missing or duplicate trial module')
    for edge in trial['ordering_edges']:
        src, dst = edge['before'], edge['after']
        require(src not in added or dst in added, 'normal consumer now requires trial')
        require(src in position and dst in position and position[src] < position[dst],
                'incorrect load order: ' + src + ' -> ' + dst)


def stage_trial(kout, external, spec, out, depmod, strip, cache):
    # Both may be symlinks to multicall programs (kmod and llvm-objcopy).
    # Preserve argv[0] so the intended mode is selected.
    return stage(kout, external, spec, out, depmod.absolute(), strip.absolute(), trial_cache=cache)


def run_profile(root, kout, external, verified, builtins, depmod, strip, cache, family, os4):
    path = root / 'Documentation/xiaomi' / ('annibale-spu-' + family + '-partitions.json')
    base = extend(json.loads(path.read_bytes()), os4_services=os4)
    normal = resolve(verified, base, builtins)
    trials = []
    for group in GROUPS:
        policy = trial_policy(base, group)
        plan = resolve(verified, policy, builtins)
        check_extension(normal, plan, group)
        with tempfile.TemporaryDirectory(prefix='annibale-isolated-') as folder:
            spec = Path(folder) / 'trial.json'
            spec.write_text(json.dumps(policy))
            out = Path(folder) / 'stage'
            report = stage_trial(kout, external, spec, out, depmod, strip, cache)
            require(not report['flashable'] and not report['complete_device'], 'unexpected output')
            files = verify_files(out, report, plan, verified['vermagic'])
            print(f"{family} {'os4' if os4 else 'common'} {group}: {len(files)} files checked",
                  file=sys.stderr, flush=True)
            trials.append({'family': family, 'os4': os4, 'group': group, 'count': len(files)})
    return trials


def run_trials(root, kout, external, verified, builtins, depmod, strip):
    # Serial profiles avoid several simultaneous strip processes on large
    # WLAN modules. Re-run the ELF, dependency and installed-file checks for
    # each independent temporary stage, including on a cache hit.
    cache = TrialStripCache()
    trials = []
    for family in ('tfa', 'sia'):
        for os4 in (False, True):
            trials.extend(run_profile(root, kout, external, verified, builtins, depmod, strip,
                                      cache, family, os4))
    return trials, cache.hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('kernel-out', 'module-stage', 'dt-images', 'devicetrees', 'depmod', 'strip'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--kernel-source', type=Path, help='Also verify the CoreSight driver ID tables')
    args = parser.parse_args()
    if args.kernel_source:
        check_trace_driver_ids(args.kernel_source)
        endpoints.check_endpoint_driver_ids(args.kernel_source)
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(args.devicetrees.resolve() / 'tools'))
    dt = check_matrix(args.dt_images)
    kout = args.kernel_out.resolve()
    external = args.module_stage.resolve()
    builtins = {module_name(Path(n).stem) for n in (kout / 'modules.builtin').read_text().splitlines()}
    verified = json.loads((external / 'verification.json').read_bytes())
    require(verify(kout, external) == verified, 'different module or symbol inventory')
    inventory = verify_inventory(json.loads((root / 'configs' / REFERENCE).read_bytes()))
    for name in sorted({n for members in GROUPS.values() for n in members}):
        require(all(name in parts[placement(name)] for parts in inventory.values()), name)
        meta, refs = module_info(Path(verified['modules'][name]['path']))
        require(meta['name'] == [name] and refs, name)
        if name in IMPORTS:
            require(IMPORTS[name] <= refs.keys(), 'missing imports for ' + name)
        check_extra_aliases(name, meta.get('alias', []))
        if name in PLATFORM_ONLY:
            tables = table_symbols(sections(Path(verified['modules'][name]['path'])))
            require(set(PLATFORM_ONLY[name]) <= tables.keys(), 'platform match table for ' + name)
        if name in ALIASES:
            require('of:N*T*C' + ALIASES[name] in meta.get('alias', []), 'alias for ' + name)
    trials, hits = run_trials(root, kout, external, verified, builtins, args.depmod, args.strip)
    print(json.dumps({'dt': dt, 'trials': trials, 'release': verified['release'],
                      'trace_driver_ids_checked': args.kernel_source is not None,
                      'reused_strip_results': hits, 'early_trial_only': sorted(EARLY_TRIAL),
                      'excluded_from_normal': GROUPS, 'limitations': REASONS,
                      'flashable': False, 'runtime_verified': False}, indent=2))


if __name__ == '__main__':
    main()
