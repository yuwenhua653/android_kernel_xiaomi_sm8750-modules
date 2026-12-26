# SPDX-License-Identifier: GPL-2.0-only
"""Check optional diagnostic bindings and their resource providers offline."""
import struct

CPUCP = '/soc/qcom,cpucp@0x17830000'
PDP0 = '/soc/qcom,pdp0@0x18980000'
PDP1 = '/soc/qcom,pdp1@0x19980000'
POOL = '/reserved-memory/vm_comm_mem_region'
AOSS = '/soc/power-controller@c300000'
THERMAL = '/soc/qcom,spmi@c42d000/qcom,pmk8550@0/sdam@7100/wr_thermal-flag@58'
CC = '/soc/qcom,cc-debug'
CLOCKS = {
    'xo_clk_src': '/soc/rsc@16500000/drv@2/clock-controller',
    **{name: f'/soc/clock-controller@{addr}' for name, addr in (
        ('cambistmclkcc', '1760000'), ('camcc', 'ade0000'), ('dispcc', 'af00000'),
        ('evacc', 'abf0000'), ('gcc', '100000'), ('gpucc', '3d90000'),
        ('gxclkctl', '3d68024'), ('tcsrcc', 'f204008'), ('videocc', 'aaf0000'))},
}
CLOCK_MAP = {k: v for k, v in CLOCKS.items() if k not in ('xo_clk_src', 'tcsrcc', 'gxclkctl')}
CLOCK_MAP.update(apsscc='/soc/syscon@16450000', gxclkctl='/soc/syscon@3d64000', mccc='/soc/syscon@240ba000')
LOGS = (
    ('cpucp', 0x81210000, ((CPUCP, 1),)),
    ('pdp0', 0x81f41000, ((PDP0, 4),)),
    ('pdp1', 0x81f61000, ((PDP1, 5), (PDP1, 4))),
)
LOG_PATHS = [f'/soc/qcom,{name}_log@0x{address:x}' for name, address, _ in LOGS]
SHARED = {'/soc/qcom,gunyah-panic-notifier': 9, '/soc/dmesg-dump': 7}
PM = '/soc/sys-pm-vx@c320000'
GLINK = '/soc/qcom,glink'
DCC = '/soc/dcc@100ff000'
GPU = '/soc/qcom,gpu-dump-skip-cdev'
IMEM = '/soc/qcom,msm-imem@14680000/sys_dbg@af8'
RDBG = {f'/soc/qcom,smp2p_interrupt_rdbg_{num}_{direction}':
        (f'qcom,smp2p-interrupt-rdbg-{num}-{direction}',
         f'/soc/qcom,smp2p-{dsp}/qcom,smp2p-rdbg{num}-{direction}')
        for num, dsp in ((2, 'adsp'), (5, 'cdsp')) for direction in ('in', 'out')}
# These three consumers are identity-only checks. Neither inspect buffers nor
# exercise logging, domain mappings, firmware or a test device.
IOMMU_PARENT = '/soc/iommu_test_device'
USECASES = ('apps', 'apps_fastmap', 'apps_atomic', 'apps_dma', 'apps_secure', 'kgsl', 'kgsl_dma')
IDENTITIES = {
    'bootmonitor': {'xiaomi,bootmonitor_pmsg': ['/soc/bootmonitor_pmsg@0xa3500000']},
    'tz_log_dlkm': {'qcom,tz-log': ['/soc/tz-log@14680720']},
    'qcom_iommu_debug': {'qcom,iommu-debug-test': [IOMMU_PARENT],
                         'qcom,iommu-debug-usecase': [f'{IOMMU_PARENT}/usecase{i}_{kind}'
                                                      for i, kind in enumerate(USECASES)]},
}
EXPECTED = {
    **IDENTITIES,
    'cpucp_log': {'qcom,cpucp-log': LOG_PATHS[:1], 'qcom,pdp-log': LOG_PATHS[1:]},
    'dcc_v2': {'qcom,dcc-v2': [DCC]},
    'debugcc_sun': {'qcom,sun-debugcc': [CC]},
    'dmesg_dumper': {'qcom,dmesg-dump': ['/soc/dmesg-dump']},
    'dump_display': {'xiaomi,dump_display': ['/soc/dump_display_region@81cf4000']},
    'gh_panic_notifier': {'qcom,gh-panic-notifier': ['/soc/qcom,gunyah-panic-notifier']},
    'gh_rm_booster': {'qcom,gh-rm-booster': ['/soc/gh-rm-booster']},
    'glink_probe': {'qcom,glink': [GLINK]},
    'gpu_dump_skip_cdev': {'qcom,gpu-dump-skip-cdev': [GPU]},
    'mi_trace': {'xiaomi,mi_trace': ['/soc/xiaomi_mi_trace']},
    'rdbg': {c: [p] for p, (c, _) in RDBG.items()},
    'sys_pm_vx': {'qcom,sys-pm-violators': [PM], 'qcom,sys-pm-sun': [PM]},
}


def cells(*args):
    return struct.pack('>' + 'I' * len(args), *args)


def describe(handle):
    """Resource subset actually used for this qualification, with resolved providers."""
    rows = {
        GLINK: {},
        THERMAL: {'reg': cells(0x58, 1)},
        # Use the resource, not the obsolete unit-address in the node name.
        IMEM: {'compatible': b'qcom,msm-imem-gpu-dump-skip\0', 'reg': cells(0xb0c, 4)},
        PM: {'reg': cells(0xc320000, 0x400), 'qcom,qmp': handle(AOSS)},
        CC: {'clocks': b''.join(handle(p) + cells(0) for p in CLOCKS.values()),
             'clock-names': b''.join(k.encode() + b'\0' for k in CLOCKS), '#clock-cells': cells(1),
             **{'qcom,' + k: handle(p) for k, p in CLOCK_MAP.items()}},
        DCC: {'reg': cells(0x100ff000, 0x1000, 0x10084000, 0x4000),
              'reg-names': b'dcc-base\0dcc-ram-base\0', 'dcc-ram-offset': cells(0x4000),
              'qcom,transaction_timeout': cells(0x80)},
        POOL: {'compatible': b'shared-dma-pool\0', 'size': cells(0, 0x800000),
               'alignment': cells(0, 0x400000)},
        GPU: {'nvmem-cells': handle(THERMAL), 'nvmem-cell-names': b'wr_thermal_flag\0',
              '#cooling-cells': cells(2)},
        '/soc/gh-rm-booster': {'qcom,rm-vmid': cells(255), 'qcom,rm-affinity-default': cells(0)},
        '/soc/dump_display_region@81cf4000': {'reg': cells(0x81cf4000, 0x800)},
        '/soc/xiaomi_mi_trace': {'mt-size': cells(1 << 20)},
    }
    for key, path in CLOCKS.items():
        if key == 'gxclkctl':
            # Preserve the observed gap. Its syscon is a separate provider.
            rows[path] = {'#power-domain-cells': cells(1), '#clock-cells': None}
        else:
            rows[path] = {'#clock-cells': cells(1)}
    for path, label in SHARED.items():
        rows[path] = {'qcom,primary-vm': b'', 'gunyah-label': cells(label), 'peer-name': cells(2),
                      'memory-region': handle(POOL), 'shared-buffer-size': cells(4096)}
    for i, (_, addr, mailbox) in enumerate(LOGS):
        rows[LOG_PATHS[i]] = {'reg': cells(addr, 65536, addr + 65536, 65536),
                              'mboxes': b''.join(handle(p) + cells(k) for p, k in mailbox),
                              'qcom,log-type': cells(i)}
    for p in (CPUCP, PDP0, PDP1):
        rows[p] = {'compatible': b'qcom,cpucp-v2\0', '#mbox-cells': cells(1)}
    for path, (_, p) in RDBG.items():
        if path.endswith('_in'):
            rows[path] = {'interrupts-extended': handle(p) + cells(0, 0),
                          'interrupt-names': b'rdbg-smp2p-in\0'}
        else:
            rows[path] = {'qcom,smem-states': handle(p) + cells(0),
                          'qcom,smem-state-names': b'rdbg-smp2p-out\0'}
    return rows


def check_diagnostics(nodes):
    refs = {}

    def enabled(path):
        while path:
            if path not in nodes or nodes[path].get('status', b'okay\0') not in (b'ok\0', b'okay\0'):
                raise ValueError('missing or disabled diagnostic resource: ' + path)
            path = path.rpartition('/')[0]

    def handle(path):
        enabled(path)
        ref = nodes[path].get('phandle', b'')
        if len(ref) != 4 or ref in (cells(0), cells(0xffffffff)) or refs.setdefault(ref, path) != path:
            raise ValueError('invalid provider: ' + path)
        return ref

    enabled('/')
    for path, expected in describe(handle).items():
        enabled(path)
        for prop, value in expected.items():
            if nodes[path].get(prop) != value:
                raise ValueError('incorrect diagnostic resource: ' + path + '/' + prop)
    wanted = {c.encode(): set(paths) for table in EXPECTED.values() for c, paths in table.items()}
    for paths in wanted.values():
        for path in paths:
            enabled(path)
    wanted[b'qcom,msm-imem-gpu-dump-skip'] = {IMEM}
    for path, props in nodes.items():
        if path.startswith(GLINK + '/'):
            raise ValueError('unexpected GLINK probe child: ' + path)
        for prop in ('phandle', 'linux,phandle', 'ibm,phandle'):
            if prop in props and (refs.get(props[prop][:4], path) != path or
                                  (props.get('phandle') in refs and props[prop] != props['phandle'])):
                raise ValueError('conflicting diagnostic provider: ' + path)
        for key in props.get('compatible', b'').lower().split(b'\0'):
            if key in wanted:
                if path not in wanted[key]:
                    raise ValueError('extra diagnostic binding: ' + path)
                wanted[key].remove(path)
    if any(wanted.values()):
        raise ValueError('missing diagnostic binding')
    return {'bindings': {name: sorted({p for paths in table.values() for p in paths})
                         for name, table in EXPECTED.items()},
            'identity_only': sorted(IDENTITIES),
            'glink_probe_children': 0, 'gxclkctl_clock_cells': 'missing', 'runtime_validated': False}


def check_diagnostic_rejections(nodes):
    cases = [(GLINK + '/extra', 'compatible', b'other\0'), (PM, 'compatible', b'qcom,sys-pm-sun\0'),
             (POOL, 'size', cells(0, 4096)), ('/soc/dmesg-dump', 'gunyah-label', cells(9)),
             (THERMAL, 'reg', cells(0x58, 4)), (IMEM, 'reg', cells(0xaf8, 4)),
             (CLOCKS['xo_clk_src'], '#clock-cells', cells(0)),
             (GPU, 'nvmem-cells', cells(0)), (PDP1, 'status', b'disabled\0'),
             (CC, 'qcom,gxclkctl', nodes[CLOCKS['gxclkctl']]['phandle']),
             (CC, 'clocks', nodes[CC]['clocks'][:-8]), (DCC, 'dcc-ram-offset', cells(0)),
             (LOG_PATHS[2], 'mboxes', nodes[LOG_PATHS[2]]['mboxes'][:8]),
             (CPUCP, 'linux,phandle', nodes[PDP0]['phandle'])]
    cases += [(path, 'status', b'disabled\0') for paths in check_diagnostics(nodes)['bindings'].values() for path in paths]
    for p, k, v in cases:
        try:
            check_diagnostics({**nodes, p: {**nodes.get(p, {}), k: v}})
        except ValueError:
            continue
        raise ValueError(f'missed diagnostic mutation: {p}/{k}')
    return len(cases)
