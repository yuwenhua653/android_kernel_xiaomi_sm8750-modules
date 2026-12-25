# SPDX-License-Identifier: GPL-2.0-only
"""Check indirect PMU and CPUCP suppliers used by the Annibale monitor probes."""
import struct

CPU = '/soc/cpu-pmu'
LLCC = '/soc/llcc-pmu@24095000'
PMU = '/soc/qcom,pmu'
# Event, CPU mask, AMU counter, CPUCP index from pmu_lib.h.
# 0xff selects a perf event instead of an architectural AMU counter.
REQUIRED_EVENTS = {(8, 255, 2, 2), (17, 255, 1, 0), (23, 255, 255, 4), (4096, 255, 255, 8)}

# Include soft prerequisites that have no ELF symbol import.
PROBE_EDGES = (
    ('qcom_cpucp', 'qcom_scmi_vendor', 'soft-pre'),
    ('qcom_scmi_vendor', 'qcom_scmi_client', 'soft-pre'),
    ('qcom_scmi_client', 'qcom_pmu_lib', 'soft-pre'),
    ('qcom_scmi_client', 'qcom_pmu_lib', 'hard'),
    ('cpu_phys_log_map', 'qcom_pmu_lib', 'hard'),
    ('cpu_phys_log_map', 'qcom_llcc_pmu', 'hard'),
    ('qcom_llcc_pmu', 'qcom_pmu_lib', 'hard'),
    ('dcvs_fp', 'qcom_dcvs', 'hard'),
    ('cmd_db', 'dcvs_fp', 'hard'),
    ('qcom_rpmh', 'dcvs_fp', 'hard'),
)


def check_probe_config(config):
    lines = config.splitlines()
    # CL0/CL1/SS3 counters are debugfs readers, while events 8 and 17 use
    # AMU, event 23 needs CPU PMUv3 and 4096 needs the LLCC PMU.
    for symbol in ('ARM64_AMU_EXTN', 'ARM_PMU', 'ARM_PMUV3', 'PERF_EVENTS', 'DEBUG_FS'):
        key = 'CONFIG_' + symbol + '='
        if [line for line in lines if line.startswith(key)] != [key + 'y']:
            raise ValueError(f'expected monitor probe configuration {key}y')


def check_probe_order(plan):
    boot = plan['partitions']['vendor_boot']
    edges = {(e['before'], e['after'], e['kind']) for e in plan['ordering_edges']}
    for supplier, consumer, kind in PROBE_EDGES:
        if (supplier, consumer, kind) not in edges or supplier not in boot or consumer not in boot or (
                boot.index(supplier) >= boot.index(consumer)):
            raise ValueError(f'missing or misordered {kind} probe supplier {supplier} for {consumer}')


def check_pmu(nodes, active):
    def instance(path, expected, alternatives=()):
        matches = [p for p, props in nodes.items() if {expected, *alternatives}.intersection(
            props.get('compatible', b'').split(b'\0')) and active(nodes, p)]
        if matches != [path] or nodes[path].get('compatible') != expected + b'\0':
            raise ValueError('missing or ambiguous PMU provider: ' + path)
        return nodes[path]

    cpu = instance(CPU, b'arm,armv8-pmuv3')
    parent = nodes.get('/soc', {}).get('interrupt-parent')
    if (not parent or cpu.get('interrupts') != struct.pack('>3I', 1, 7, 4) or 'interrupts-extended' in cpu or
            cpu.get('interrupt-parent', parent) != parent):
        raise ValueError('unexpected CPU PMU interrupt routing')

    llcc = instance(LLCC, b'qcom,llcc-pmu-ver2', (b'qcom,llcc-pmu-ver1',))
    # qcom_llcc_pmu_probe looks up a named resource, then indexes idx_tbl
    # with the physical CPU number for each of Annibale's eight CPUs.
    if (llcc.get('reg') != struct.pack('>2I', 0x24095000, 0x300) or
            llcc.get('reg-names') != b'lagg-base\0' or
            llcc.get('qcom,idx-tbl') != struct.pack('>8I', 2, 3, 4, 5, 6, 7, 0, 1)):
        raise ValueError('invalid LLCC PMU window or CPU counter map')

    pmu = instance(PMU, b'qcom,pmu')
    data = pmu.get('qcom,pmu-events-tbl', b'')
    if (len(data) % 16 or 'qcom,ignore-llcc-setup' in pmu or pmu.get('qcom,long-counter') != b'' or
            not REQUIRED_EVENTS.issubset(struct.iter_unpack('>4I', data))):
        raise ValueError('incomplete AMU, CPUCP or LLCC event configuration')


def pmu_cases(nodes):
    data = nodes[PMU]['qcom,pmu-events-tbl']
    inst = data.index(struct.pack('>4I', 8, 255, 2, 2))
    return (
        (CPU, 'status', b'disabled\0'),
        (CPU, 'interrupts', bytes(12)),
        (CPU, 'interrupts-extended', bytes(4)),
        (LLCC, 'status', b'disabled\0'),
        (LLCC, 'compatible', b'qcom,llcc-pmu-ver1\0'),
        (LLCC, 'reg', bytes(8)),
        (LLCC, 'reg-names', b'wrong-base\0'),
        (LLCC, 'qcom,idx-tbl', nodes[LLCC]['qcom,idx-tbl'][:-4]),
        (LLCC, 'qcom,idx-tbl', bytes(32)),
        (PMU, 'qcom,ignore-llcc-setup', b''),
        (PMU, 'qcom,pmu-events-tbl', data[:inst+8] + bytes(4) + data[inst+12:]),
        (PMU, 'qcom,pmu-events-tbl', data[:inst+12] + bytes(4) + data[inst+16:]),
    )


def check_pmu_cases(nodes, active):
    cases = pmu_cases(nodes)
    for path, prop, bad in cases:
        changed = {**nodes, path: {**nodes[path], prop: bad}}
        try:
            check_pmu(changed, active)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid PMU input {path} {prop}')
    return len(cases)
