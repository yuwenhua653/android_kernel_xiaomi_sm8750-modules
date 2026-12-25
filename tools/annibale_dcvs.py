# SPDX-License-Identifier: GPL-2.0-only
"""Validate Annibale's merged DCVS graph for the OSS memlat and bwmon drivers."""
from annibale_board import active
from annibale_dt_equivalence import phandles, require
from annibale_fdt import cells


def check_dcvs(tree):
    """Match the three Sun/Sunp memory domains and both LLCC bandwidth monitors."""
    nodes = tree.nodes
    refs = phandles(tree)

    def words(path, key):
        raw = nodes[path].get(key, b'')
        require(raw and len(raw) % 4 == 0, f'{path}: missing or malformed {key}')
        return cells(raw)

    def expect(path, key, *values):
        require(words(path, key) == list(values), f'{path}: unexpected {key}')

    def node(path, compat=None):
        require(path in nodes and active(nodes, path), f'unavailable DCVS node {path}')
        if compat:
            require(compat in nodes[path].get('compatible', b'').split(b'\0'),
                    f'{path}: expected {compat!r}')
        return path

    def link(path, key, compat=None):
        handles = words(path, key)
        require(len(handles) == 1 and handles[0] in refs, f'{path}: invalid {key} phandle')
        return node(refs[handles[0]], compat)

    def children(path, names):
        actual = {p.rsplit('/', 1)[1] for p in tree.children(path) if active(nodes, p)}
        require(actual == set(names), f'{path}: unexpected DCVS children {sorted(actual)}')

    def matching(*compat):
        return {p for p, n in nodes.items() if set(compat).intersection(
                n.get('compatible', b'').split(b'\0')) and active(nodes, p)}

    dcvs = '/soc/qcom,dcvs'
    memlat = '/soc/qcom,memlat'
    pmu = '/soc/qcom,pmu'
    for p, c in ((dcvs, b'qcom,dcvs'), (memlat, b'qcom,memlat'), (pmu, b'qcom,pmu')):
        require(matching(c) == {p}, f'expected a single active {p}')

    # pmu_lib.c uses four columns per event. These four events must cover
    # every possible CPU. Extra events in some firmware tables are optional.
    raw = words(pmu, 'qcom,pmu-events-tbl')
    require(len(raw) % 4 == 0 and len(raw) < 8 * 4 and
            len(set(raw[::4])) == len(raw) // 4 and all(raw[::4]) and all(raw[1::4]),
            'invalid PMU event layout')
    events = dict(zip(raw[::4], raw[1::4]))
    require(all(events.get(ev) == 0xff for ev in (8, 17, 23, 4096)),
            'incomplete PMU coverage for memlat')
    for key, default in (('qcom,inst-ev', 8), ('qcom,cyc-ev', 17)):
        if key in nodes[memlat]:
            expect(memlat, key, default)
    cpus = ['/cpus/cpu@' + addr for addr in ('0', '100', '200', '300', '400', '500', '10000', '10100')]
    for cpu in cpus:
        require(nodes[node(cpu)].get('device_type') == b'cpu\0', f'invalid CPU {cpu}')
    gold, prime = cpus[:6], cpus[6:]
    cpu_map = node('/cpus/cpu-map')
    children(cpu_map, ('cluster0', 'cluster1'))
    for i, cluster in enumerate((gold, prime)):
        base = node(cpu_map + '/cluster' + str(i))
        children(base, ('core' + str(j) for j in range(len(cluster))))
        for j, cpu in enumerate(cluster):
            require(link(base + '/core' + str(j), 'cpu') == cpu, 'wrong CPU topology')
    node('/soc/qcom,scmi', b'arm,scmi')
    expect(node('/soc/qcom,scmi/protocol@80'), 'reg', 0x80)
    require(len(matching(b'qcom,dcvs-fp')) == 1, 'ambiguous or missing DCVS fast voter')
    # hw type, bus width, cache-miss event, ICC provider, endpoint IDs, CPU map per monitor.
    domains = {
        'ddr': (0, 4, 4096, b'qcom,sun-mc_virt', (3, 513),
                {'gold': gold, 'prime': prime, 'gold-compute': cpus, 'prime-latfloor': prime}),
        'llcc': (1, 16, 23, b'qcom,sun-gem_noc', (2, 553),
                 {'gold': gold, 'prime': prime, 'gold-compute': cpus}),
        'ddrqos': (3, 1, 4096, b'qcom,sun-mc_virt', (3, 513),
                   {'gold': cpus, 'prime': prime, 'prime-latfloor': prime}),
    }
    for key in ('qcom,fe-stall-ev', 'qcom,be-stall-ev'):
        if key in nodes[memlat]:
            event = words(memlat, key)
            require(len(event) == 1 and events.get(event[0]) == 0xff, f'bad {key}')
    children(dcvs, domains)
    children(memlat, domains)
    tables = {}
    for name, (kind, width, miss, fabric, ids, monitors) in domains.items():
        hw = node(dcvs + '/' + name, b'qcom,dcvs-hw')
        expect(hw, 'qcom,dcvs-hw-type', kind)
        expect(hw, 'qcom,bus-width', width)
        freq = words(link(hw, 'qcom,freq-tbl'), 'qcom,freq-tbl')
        require(freq == sorted(set(freq)) and (freq == [0, 1] if kind == 3 else freq[0] > 0),
                f'invalid {name} DCVS frequency table')
        tables[name] = freq
        children(hw, ('sp',) if kind == 3 else ('sp', 'fp'))
        slow = node(hw + '/sp', b'qcom,dcvs-path')
        expect(slow, 'qcom,dcvs-path-type', 0)
        icc = words(slow, 'interconnects')
        require(len(icc) == 4 and icc[0] == icc[2] and icc[0] in refs and tuple(icc[1::2]) == ids,
                f'invalid {name} ICC endpoints')
        expect(node(refs[icc[0]], fabric), '#interconnect-cells', 1)
        sample = slow
        if kind != 3:
            sample = node(hw + '/fp', b'qcom,dcvs-path')
            expect(sample, 'qcom,dcvs-path-type', 1)
            voter = link(sample, 'qcom,fp-voter', b'qcom,dcvs-fp')
            require(nodes[voter].get('qcom,ddr-bcm-name') == b'MC4\0' and
                    nodes[voter].get('qcom,llcc-bcm-name') == b'SH5\0', 'wrong fast voter')
        group = node(memlat + '/' + name, b'qcom,memlat-grp')
        require(link(group, 'qcom,target-dev') == hw and link(group, 'qcom,sampling-path') == sample
                and 'qcom,threadlat-path' not in nodes[group], f'misrouted {name} sampling path')
        expect(group, 'qcom,miss-ev', miss)
        for key in ('qcom,access-ev', 'qcom,wb-ev'):
            if key in nodes[group]:
                event = words(group, key)
                require(len(event) == 1 and events.get(event[0]) == 0xff, f'bad {key}')
        children(group, monitors)
        for label, targets in monitors.items():
            mon = node(group + '/' + label, b'qcom,memlat-mon')
            require([refs.get(x) for x in words(mon, 'qcom,cpulist')] == targets, f'wrong CPUs: {mon}')
            require(nodes[mon].get('qcom,sampling-enabled') == b'' and
                    ('qcom,compute-mon' in nodes[mon]) == (label == 'gold-compute') and
                    not {'qcom,threadlat-enabled', 'qcom,cpucp-enabled'}.intersection(nodes[mon]),
                    f'wrong monitor type: {mon}')
            # On this board the pairs are inline. The driver divides the first
            # cell of each pair by 1000 and uses zero MHz as its end marker.
            pairs = words(mon, 'qcom,cpufreq-memfreq-tbl')
            mhz = [x // 1000 for x in pairs[::2]]
            mem = pairs[1::2]
            require(len(pairs) >= 4 and len(pairs) % 2 == 0 and pairs[0] not in refs and
                    mhz[0] > 0 and mhz == sorted(set(mhz)) and mem == sorted(mem) and
                    set(mem).issubset(freq), f'bad CPU to memory table: {mon}')

    # Both MON2 devices use IRQF_SHARED and two named windows. Their secondary
    # LLCC -> DDR map is independent of the memlat CPU frequency maps.
    bw = {'/soc/qcom,bwmon-llcc-gold@240B3300': 0x240b3300,
          '/soc/qcom,bwmon-llcc-prime@240B7300': 0x240b7300}
    require(matching(b'qcom,bwmon', b'qcom,bwmon2', b'qcom,bwmon3', b'qcom,bwmon4',
                     b'qcom,bwmon5') == set(bw), 'unexpected active bandwidth monitors')
    irq = link('/soc', 'interrupt-parent', b'arm,gic-v3')
    expect(irq, '#interrupt-cells', 3)
    for path, addr in bw.items():
        node(path, b'qcom,bwmon4')
        expect(path, 'reg', addr + 0x100, 0x300, addr, 0x200)
        expect(path, 'interrupts', 0, 581, 4)
        require(nodes[path].get('reg-names') == b'base\0global_base\0' and
                ('qcom,map-ne' in nodes[path]) == (addr == 0x240b3300) and
                'interrupts-extended' not in nodes[path] and
                ('interrupt-parent' not in nodes[path] or link(path, 'interrupt-parent') == irq),
                f'invalid MMIO or IRQ routing: {path}')
        expect(path, 'qcom,mport', 0)
        expect(path, 'qcom,hw-timer-hz', 19200000)
        expect(path, 'qcom,count-unit', 65536)
        require(link(path, 'qcom,target-dev') == dcvs + '/llcc', f'invalid primary vote: {path}')
        aux = link(path, 'qcom,second-vote')
        require(aux == '/soc/qcom,llcc-ddr-vote' and link(aux, 'qcom,target-dev') == dcvs + '/ddr',
                f'invalid secondary vote: {path}')
        mapping = words(aux, 'qcom,secondary-map')
        require(len(mapping) == 14 and mapping[::2] == tables['llcc'] and mapping[1::2] ==
                [547000, 1555000, 2092000, 3187000, 3686000, 4224000, 4761000] and
                set(mapping[1::2]).issubset(tables['ddr']), 'invalid LLCC to DDR map')
    return {'groups': len(domains), 'monitors': sum(len(x[-1]) for x in domains.values()),
            'bwmon': len(bw)}
