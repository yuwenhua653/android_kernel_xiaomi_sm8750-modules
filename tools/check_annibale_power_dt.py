#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Audit enabled Sun power nodes and typed supplier references in final DTBs.

Checks static wiring, not successful probes, cooling operation or suspend entry.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from annibale_native_dt import read_profile

COMPAT = {'qcom,lpm-cluster-dev': 3, 'qcom,regulator-ocp-notifier': 1,
          'qcom,cpufreq-thermal': 1, 'qcom,tsens-v2': 4,
          'qcom,thermal-pause': 1, 'qcom,cpufreq-cdev': 1,
          'qcom,spmi-adc5-gen3': 1, 'qcom,spmi-temp-alarm': 12,
          'qcom,rpmh-stats-v4': 1, 'qcom,ddr-cooling-device': 1,
          'qcom,devfreq-cdev': 1}
TYPED = {'mboxes': '#mbox-cells', 'clocks': '#clock-cells',
         'power-domains': '#power-domain-cells', 'interconnects': '#interconnect-cells',
         'io-channels': '#io-channel-cells'}
SINGLE = {'nvmem-cells', 'qcom,qmp', 'qcom,devfreq', 'interrupt-parent'}
# MPIDRs and SCMI performance domains in the Sun CPU description.
CPU_DOMAINS = {0x000: 0, 0x100: 0, 0x200: 0, 0x300: 0, 0x400: 0, 0x500: 0,
               0x10000: 1, 0x10100: 1}


def require(value, message):
    if not value:
        raise ValueError(message)


def enabled(nodes, path):
    while True:
        if nodes[path].get('status', b'okay\0') not in (b'ok\0', b'okay\0'):
            return False
        if path == '/':
            return True
        path = path.rsplit('/', 1)[0] or '/'


def inspect_charger(tree, cells):
    nodes = tree.nodes
    devices = {}
    for compatible, bus, address in (('sc8585_master', 'qupv3_se5_i2c', 0x6e),
                                     ('ti,bq27z561_master', 'qupv3_se5_i2c', 0x55),
                                     ('hl7603', 'qupv3_se6_i2c', 0x77)):
        matches = [p for p, n in nodes.items() if compatible.encode() in
                   n.get('compatible', b'').split(b'\0') and enabled(nodes, p)]
        require(len(matches) == 1, f'{compatible}: expected one active device')
        path = matches[0]
        require(path.rsplit('/', 1)[0] == tree.symbol(bus) and cells(nodes[path]['reg']) == [address],
                f'{compatible}: wrong I2C controller or address')
        devices[compatible] = path
    pump = nodes[devices['sc8585_master']]
    require(cells(pump.get('ic_role', b'')) == [0], 'charge pump is not configured as master')
    tlmm = tree.symbol('tlmm')
    require(enabled(nodes, tlmm) and cells(nodes[tlmm]['#gpio-cells']) == [2], 'missing TLMM GPIO provider')
    phandle = cells(nodes[tlmm]['phandle'])
    for prop, pin in (('cp-int', 68), ('cp-nlpm-gpio', 110)):
        require(cells(pump.get(prop, b'')) == phandle + [pin, 0], f'{prop}: wrong TLMM pin or flags')
    for prop in ('bus-ovp-threshold', 'usb-ovp-threshold', 'bus-ocp-threshold'):
        limits = cells(pump.get(prop, b''))
        require(len(limits) == 3 and all(limits), f'{prop}: missing charge-pump mode limits')
    return devices


def inspect_vbat_monitor(tree, cells):
    """The wired-only monitor must match the final, enabled board topology."""
    nodes = tree.nodes
    matches = {}
    for compat in ('mca,business_charger', 'mca,vbat_ovp_monitor', 'xiaomi,strategy_fg',
                   'mca,platform_wireless', 'mca,basic_wireless', 'mca,quick_wireless'):
        paths = [p for p, n in nodes.items() if compat.encode() in
                 n.get('compatible', b'').split(b'\0') and enabled(nodes, p)]
        if compat.endswith('_wireless'):
            require(not paths, f'{compat}: unexpected wireless provider')
            continue
        require(len(paths) == 1, f'{compat}: expected one enabled node')
        matches[compat] = paths[0]
    charger = matches['mca,business_charger']
    monitor = matches['mca,vbat_ovp_monitor']
    require(charger != monitor and charger.rsplit('/', 1)[0] == monitor.rsplit('/', 1)[0],
            'VBAT monitor and charger must be siblings')
    for path, prop in ((charger, 'support-wls'), (monitor, 'fg_type'),
                       (matches['xiaomi,strategy_fg'], 'fg_type')):
        raw = nodes[path].get(prop, b'')
        require(len(raw) == 4 and cells(raw) == [0],
                f'{path}: missing or unexpected {prop}')
    return matches


def inspect(tree, cells):
    nodes = tree.nodes
    ph = {cells(p['phandle'])[0]: n for n, p in nodes.items() if 'phandle' in p}
    selected, counts = {}, {}
    for compat, count in COMPAT.items():
        names = [n for n, p in nodes.items() if compat.encode() in p.get('compatible', b'').split(b'\0') and enabled(nodes, n)]
        require(len(names) == count, f'{compat}: expected {count} active nodes, got {len(names)}')
        counts[compat] = len(names)
        selected.update({n: nodes[n] for n in names})
    cpus = {n: p for n, p in nodes.items() if p.get('device_type') == b'cpu\0' and enabled(nodes, n)}
    require(len(cpus) == len(CPU_DOMAINS), 'expected eight active SCMI CPUs')
    selected.update(cpus)
    seen_mpidrs = set()
    references = {}
    for name, props in selected.items():
        refs = {}
        for key, value in props.items():
            if key not in TYPED and key not in SINGLE and not key.endswith('-supply'):
                continue
            data, index, items = cells(value), 0, []
            if key.endswith('-supply'):
                require(len(data) == 1, f'{name}:{key}: expected one regulator phandle')
            while index < len(data):
                require(data[index] in ph, f'{name}:{key}: unresolved provider')
                path = ph[data[index]]
                require(enabled(nodes, path), f'{name}:{key}: disabled provider {path}')
                count_key = TYPED.get(key)
                if count_key:
                    require(count_key in nodes[path], f'{path}: missing {count_key}')
                    count_cells = cells(nodes[path][count_key])
                    require(len(count_cells) == 1, f'{path}: invalid {count_key}')
                    count = count_cells[0]
                else:
                    count = 0
                require(index + count + 1 <= len(data), f'{name}:{key}: truncated provider arguments')
                items.append({'provider': path, 'args': data[index + 1:index + count + 1]})
                index += count + 1
            refs[key] = items
        references[name] = refs
        compat = props.get('compatible', b'').split(b'\0')
        if b'qcom,regulator-ocp-notifier' in compat:
            require(sum(k.endswith('-supply') for k in refs) == 69, 'expected 69 OCP regulator supplies')
            require(len(refs.get('nvmem-cells', [])) == 2, 'OCP needs both SDAM cells')
        if b'qcom,cpufreq-thermal' in compat:
            require(len(refs.get('mboxes', [])) == 2, 'CPU thermal needs two CPUCP mailboxes')
            require(cells(props.get('qcom,policy-cpus', b'')) == [0, 6], 'wrong CPU policy representatives')
        if b'qcom,lpm-cluster-dev' in compat:
            require(len(refs.get('power-domains', [])) == 1, 'LPM needs PSCI cluster domain')
        if b'qcom,ddr-cooling-device' in compat:
            require(len(refs.get('interconnects', [])) == 2, 'DDR cooling needs interconnect endpoints')
        if b'qcom,devfreq-cdev' in compat:
            require(len(refs.get('qcom,devfreq', [])) == 1, 'GPU cooling needs devfreq supplier')
        if name in cpus:
            reg = cells(props.get('reg', b''))
            require(len(reg) == 2 and reg[0] == 0 and reg[1] in CPU_DOMAINS,
                    f'{name}: unexpected CPU MPIDR {reg}')
            mpidr = reg[1]
            require(mpidr not in seen_mpidrs, f'{name}: duplicate CPU MPIDR {mpidr:#x}')
            seen_mpidrs.add(mpidr)
            clocks = refs.get('clocks', [])
            domain = CPU_DOMAINS[mpidr]
            require(len(clocks) == 1 and clocks[0]['args'] == [domain],
                    f'{name}: expected SCMI performance domain {domain}')
            provider = nodes[clocks[0]['provider']]
            require(cells(provider.get('reg', b'')) == [0x13], 'CPU clock is not SCMI performance protocol 0x13')
    return {'active_nodes': counts, 'cpus': len(cpus), 'references': references}


def inspect_board_services(tree, cells):
    """Verify devices whose suppliers cannot be inferred from ELF imports."""
    nodes = tree.nodes
    by_id = {cells(n['phandle'])[0]: p for p, n in nodes.items() if 'phandle' in n}

    def locate(compatible):
        matches = [p for p, n in nodes.items() if
                   compatible.encode() in n.get('compatible', b'').split(b'\0') and enabled(nodes, p)]
        require(len(matches) == 1, 'expected one enabled ' + compatible)
        return matches[0]

    pon = locate('qcom,pm8998-pon')
    keys = [nodes[p].get('compatible', b'').split(b'\0')[0].decode()
            for p in tree.children(pon) if enabled(nodes, p)]
    require(sorted(keys) == sorted('qcom,pmk8350-' + s for s in
            ('pwrkey', 'resin', 'pwrkey-bark', 'pwrkey-resin-bark')), 'wrong PMK8550 PON children')
    require(cells(nodes[pon]['reg']) == [0x1300, 0x800], 'wrong PON register windows')

    routes = {}
    for peer, pid, client in (('adsp', 2, 3), ('cdsp', 5, 6), ('modem', 1, 2), ('soccp', 19, 46)):
        path = '/soc/qcom,smp2p-' + peer
        props = nodes[path]
        irq = cells(props['interrupt-parent'])
        ipcc = by_id.get(irq[0]) if len(irq) == 1 else None
        require(enabled(nodes, path) and props['compatible'] == b'qcom,smp2p\0' and
                cells(props['qcom,remote-pid']) == [pid] and ipcc and enabled(nodes, ipcc) and
                b'qcom,ipcc' in nodes[ipcc]['compatible'].split(b'\0') and
                cells(props['interrupts']) == [client, 2, 1] and
                cells(props['mboxes']) == irq + [client, 2], 'broken SMP2P route: ' + peer)
        routes[peer] = pid
    channels = [p for p, n in nodes.items() if n.get('qcom,glink-channels') == b'IPCRTR\0'
                and enabled(nodes, p)]
    require(len(channels) == 3 and all(any(p.startswith('/soc/remoteproc-' + peer + '@')
            and p.endswith('/glink-edge/qcom,' + endpoint + '_qrtr') for p in channels)
            for peer, endpoint in [('mss', 'modem'), ('adsp', 'adsp'), ('cdsp', 'cdsp')]),
            'expected ADSP, CDSP and modem IPCRTR transports')
    cdsp = locate('qcom,msm-cdsprm-rpmsg')
    require(cdsp.startswith('/soc/remoteproc-cdsp@') and
            nodes[cdsp]['qcom,glink-channels'] == b'cdsprmglink-apps-dsp\0', 'wrong CDSP RM endpoint')

    cooler = locate('qcom,userspace-cooling-devices') + '/display-fps'
    require(enabled(nodes, cooler) and cells(nodes[cooler]['qcom,max-level']) == [16] and
            cells(nodes[cooler]['#cooling-cells']) == [2], 'invalid display-fps cooling device')
    ir = nodes[locate('ir-spi')]
    require(cells(ir['reg']) == [0] and cells(ir['spi-max-frequency']) == [19200000],
            'unexpected IR chip select or frequency')
    wifi = nodes[locate('xiaomi,xiaomi-wifi')]
    require(cells(wifi['gpio']) == cells(nodes[tree.symbol('tlmm')]['phandle']) + [79, 0] and
            cells(wifi['debounce-time']) == [30], 'unexpected Wi-Fi SAR input')
    return {'pon_children': sorted(keys), 'smp2p': routes, 'ipcrtr': sorted(channels),
            'display_cooling': cooler, 'cdsp_rm': cdsp}


QMI_SENSORS = {'sdr0_pa': 72, 'sdr0': 38, 'mmw0': 46, 'mmw1': 47,
               'mmw2': 48, 'mmw3': 49, 'mmw_ific0': 50}
QMI_COOLERS = {
    'cdsp': (67, {'cdsp_sw', 'cdsp_sw_hvx', 'cdsp_sw_hmx', 'cdsp_hw'}),
    'modem': (0, {prefix + sub + '_dsc'
                  for prefix in ('modem_lte', 'modem_nr', 'modem_nr_scg', 'pa_lte_sdr0',
                                 'pa_nr_sdr0', 'pa_nr_sdr0_scg', 'mmw0', 'mmw1', 'mmw2', 'mmw3')
                  for sub in ('', '_sub1')} | {'cpuv_restriction_cold', 'bcl'}),
}


def inspect_qmi_thermal(tree, cells):
    """Check QMI service instances and the sensor IDs used by the thermal core."""
    nodes = tree.nodes
    sensors = '/soc/qmi-ts-sensors'
    cooling = '/soc/qmi-tmd-devices'

    def children(parent):
        return [p for p in tree.children(parent) if enabled(nodes, p)]

    require(nodes[sensors]['compatible'] == b'qcom,qmi-sensors\0' and
            children(sensors) == [sensors + '/modem'], 'incorrect QMI sensor provider')
    modem = nodes[sensors + '/modem']
    names = modem['qcom,qmi-sensor-names'].decode().rstrip('\0').split('\0')
    require(cells(modem['qcom,instance-id']) == [0] and sorted(names) == sorted(QMI_SENSORS),
            'wrong QMI sensor instance or channels')
    handle = cells(nodes[sensors]['phandle'])
    for zone, index in QMI_SENSORS.items():
        path = '/soc/thermal-zones/' + zone
        require(enabled(nodes, path) and cells(nodes[path]['thermal-sensors']) == handle + [index],
                'QMI thermal zone has the wrong sensor: ' + zone)

    require(nodes[cooling]['compatible'] == b'qcom,qmi-cooling-devices\0' and
            set(children(cooling)) == {cooling + '/' + s for s in QMI_COOLERS},
            'unexpected QMI cooling providers')
    for name, (instance, expected) in QMI_COOLERS.items():
        path = cooling + '/' + name
        devices = children(path)
        clients = [nodes[p]['qcom,qmi-dev-name'].decode().rstrip('\0') for p in devices]
        require(cells(nodes[path]['qcom,instance-id']) == [instance] and
                sorted(clients) == sorted(expected) and
                all(cells(nodes[p]['#cooling-cells']) == [2] for p in devices),
                'wrong QMI cooling instance or clients: ' + name)
    return {'sensors': QMI_SENSORS, 'cooling_clients': {name: len(clients)
            for name, (_, clients) in QMI_COOLERS.items()}}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--devicetrees', type=Path, required=True)
    ap.add_argument('--dt-images', type=Path, required=True)
    ap.add_argument('--report', type=Path, required=True)
    args = ap.parse_args()
    sys.path.insert(0, str(args.devicetrees / 'tools'))
    from annibale_fdt import Fdt, cells
    from annibale_restart_wifi import inspect_board, reject_mutations
    from annibale_boot_stats import check_boot
    from annibale_sleepmon import check_sleepmon, check_sleepmon_rejections
    from annibale_llcc import check_llcc, check_llcc_rejections
    from annibale_ipc import inspect_ipc, check_ipc_rejections
    from annibale_peripherals import check_peripherals, negative_checks
    from annibale_monitor_inputs import check_pmu, check_pmu_cases
    from annibale_media_clocks import check_clocks, negative_checks as reject_clock_changes
    report = json.loads((args.dt_images / 'validation.json').read_text())
    results = {}
    for family in ('tfa', 'sia'):
        for mode in ('default', 'native'):
            _, _, merged_hashes = read_profile(args.dt_images, report, family, mode)
            for base, expected_hash in merged_hashes.items():
                path = args.dt_images / f'{family}-{mode}' / (base + '.dtb')
                data = path.read_bytes()
                actual_hash = hashlib.sha256(data).hexdigest()
                require(actual_hash == expected_hash, 'merged DTB differs from image qualification: ' + str(path))
                tree = Fdt(data)
                result = inspect(tree, cells)
                result['charging_devices'] = inspect_charger(tree, cells)
                result['wired_vbat_monitor'] = inspect_vbat_monitor(tree, cells)
                result['restart_wifi'] = inspect_board(tree.nodes, enabled)
                result['restart_wifi_rejections'] = reject_mutations(tree.nodes, enabled)
                result['board_services'] = inspect_board_services(tree, cells)
                result['qmi_thermal'] = inspect_qmi_thermal(tree, cells)
                result['ipc'] = inspect_ipc(tree, cells)
                result['boot_counters'] = check_boot(tree.nodes)
                result['adsp_sleepmon'] = check_sleepmon(tree.nodes)
                result['adsp_sleepmon_rejections'] = check_sleepmon_rejections(tree.nodes)
                result['llcc_perfmon'] = check_llcc(tree.nodes)
                result['llcc_perfmon_rejections'] = check_llcc_rejections(tree.nodes)
                result['ipc_rejections'] = check_ipc_rejections(tree, cells)
                result['peripherals'] = check_peripherals(tree.nodes, enabled)
                result['peripheral_rejections'] = negative_checks(tree.nodes, enabled)
                check_pmu(tree.nodes, enabled)
                result['pmu_rejections'] = check_pmu_cases(tree.nodes, enabled)
                result['media_clocks'] = check_clocks(tree.nodes, enabled)
                result['media_clock_rejections'] = reject_clock_changes(tree.nodes, enabled)
                result['sha256'] = actual_hash
                results[str(path.relative_to(args.dt_images))] = result
    args.report.write_text(json.dumps({'status': 'power_dt_passed', 'hardware_verified': False, 'dtbs': results}, indent=2) + '\n')
    print(f'PASS: {len(results)} merged DTBs; power/thermal nodes and typed suppliers; runtime unverified')


if __name__ == '__main__':
    main()
