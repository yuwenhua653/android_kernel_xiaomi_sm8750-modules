# SPDX-License-Identifier: GPL-2.0-only
"""Offline Sun/Sunp CoreSight endpoints. No hardware access or driver activation."""
from collections import Counter
from pathlib import Path
import re

import annibale_trace_inventory as trace
from annibale_trace_inventory import AOSS, ATCLK, PD, PID, PRIME, words


# drivers/hwtracing/coresight. Pin the complete ID tables for ELF/source checks,
# but only the first ID for each driver (BB922 for CTI) occurs on this board.
AMBA = {
    'cti': (0xfffff, (0xbb906, 0xbb922, 0xbb9a8, 0xbb9aa, 0xbb9da, 0xbb9ed)),
    'stm': (0xfffff, (0xbb962, 0xbb963)),
    'tmc': (0xfffff, (0xbb961, 0xbb9e8, 0xbb9e9, 0xbb9ea)),
    'tpda': (0x3ffff, (0x3b969,)),
    'trace_noc': (0xfff00, (0xf0c00,)),
    'tgu': (0x3ffff, (0x3b999,)),
}
INTERNAL = {
    'dummy': ('arm,coresight-dummy-source', 'arm,coresight-dummy-sink'),
    'qmi': ('qcom,coresight-qmi',),
    'remote_etm': ('qcom,coresight-remote-etm',),
    'tmc_sec': ('qcom,coresight-secure-etr',),
    'uetm': ('qcom,coresight-uetm',),
}
ENDPOINT_MODULES = tuple('coresight_' + k for k in (*AMBA, *INTERNAL))
ALIASES = {'coresight_' + k: () for k in INTERNAL}
for _kind in ('cti', 'stm', 'tmc'):
    ALIASES['coresight_' + _kind] = tuple(f'amba:d???{i:05X}' for i in AMBA[_kind][1])
ALIASES.update({
    'coresight_tpda': ('amba:d???[37BF]B969',),
    'coresight_trace_noc': ('amba:d???F0C??',),
    'coresight_tgu': (),  # Registered ID table without MODULE_DEVICE_TABLE.
    'stm_core': (), 'usb_f_qdss': ('usbfunc:qdss',),
})


def check_endpoint_aliases(name, aliases):
    """Check raw .modinfo strings including duplicate, missing or extra aliases."""
    key = name.removesuffix('.ko').replace('-', '_')
    if key not in ALIASES or sorted(aliases) != sorted(ALIASES[key]):
        raise ValueError('unexpected CoreSight endpoint aliases: ' + name)


def check_endpoint_driver_ids(kernel):
    """Cross-check actual paired driver tables, including six alias-less drivers."""
    root = Path(kernel) / 'drivers/hwtracing/coresight'
    header = (root / 'coresight-priv.h').read_text().replace('\\\n', ' ')
    for macro in ('CS_AMBA_ID', 'CS_AMBA_ID_DATA', 'CS_AMBA_UCI_ID'):
        definition = re.search(r'#define\s+' + macro + r'\([^\n]+', header)
        if not definition or not re.search(r'(?:\.mask\s*=|__CS_AMBA_UCI_ID\(pid,)\s*0x0*fffff\b',
                                            definition[0]):
            raise ValueError('changed CoreSight ID mask: ' + macro)
    for kind in (*AMBA, *INTERNAL):
        stem = kind.replace('_', '-') + ('-core' if kind in ('cti', 'tmc') else '')
        src = (root / f'coresight-{stem}.c').read_text()
        src = re.sub(r'/\*.*?\*/|//[^\n]*', '', src, flags=re.S)
        field, bus = ('id_table', 'amba') if kind in AMBA else ('of_match_table', 'of')
        match = re.search(r'\.' + field + r'\s*=\s*(\w+)', src)
        if not match:
            raise ValueError('missing CoreSight driver match: ' + kind)
        label = match[1]
        table = re.search(r'\b' + label + r'\s*\[\]\s*=\s*\{(.*?)\n\};', src, re.S)
        exports = re.findall(r'MODULE_DEVICE_TABLE\(\s*(\w+)\s*,\s*(\w+)\s*\)', src)
        if not table or exports != ([(bus, label)] if ALIASES['coresight_' + kind] else []):
            raise ValueError('changed CoreSight table export: ' + kind)
        if kind in INTERNAL:
            ids = re.findall(r'\.compatible\s*=\s*"([^"]+)"', table[1])
            valid = tuple(ids) == INTERNAL[kind]
        else:
            rows = [(int(i, 0), 0xfffff) for i in
                    re.findall(r'CS_AMBA_(?:UCI_)?ID(?:_DATA)?\(\s*(\w+)', table[1])]
            rows += [(int(i, 0), int(m, 0)) for i, m in
                     re.findall(r'\.id\s*=\s*(\w+),\s*\.mask\s*=\s*(\w+)', table[1])]
            mask, ids = AMBA[kind]
            valid = rows == [(i, mask) for i in ids]
        if not valid:
            raise ValueError('changed CoreSight endpoint IDs: ' + kind)


CSR = '/soc/csr@10001000'
SMMU = '/soc/apps-smmu@15000000'
BUFFER = '/reserved-memory/qdss_apps_region@82800000'
TRIG = '/soc/pinctrl@f000000/trigout_a'
CTI_OFF = {
    0x10813000, 0x10901000, 0x10961000, 0x10962000, 0x10a05000, 0x10b21000,
    0x10b35000, 0x10b41000, 0x10b42000, 0x10b4b000, 0x10b51000, 0x10cc2000,
    0x10cc3000, 0x10cd1000, 0x10d21000,
}
BASES = {
    'cti': CTI_OFF | {
        0x10010000, 0x10802000, 0x1080b000, 0x10831000, 0x10985000, 0x1098b000,
        0x109a0000, 0x109a1000, 0x109a2000, 0x109c1000, 0x10b00000, 0x10b85000,
        0x10ba5000, 0x10c62000, 0x10d05000, 0x10d07000, 0x10d09000, 0x12100000, 0x12195000,
    },
    'tpda': {0x10004000, 0x10803000, 0x10851000, 0x10986000, 0x10a0f000, 0x10b08000,
             0x10c08000, 0x10c38000, 0x10c71000, 0x10cc4000, 0x12196000},
    'trace_noc': {0x10ba0000, 0x10a00000, 0x10d00000, 0x10b80000, 0x109ab000},
    'tgu': {0x10b0e000, 0x10b0f000, 0x10b10000},
    'tmc': {0x13408000, 0x13409000, 0x13d08000, 0x13d09000, 0x10b05000, 0x10048000, 0x1004f000},
    'stm': {0x10002000},
}
NOC_NAMES = {0x10ba0000: 'traceNoc', 0x10a00000: 'tn@0x', 0x10d00000: 'TN',
             0x10b80000: 'TN', 0x109ab000: 'tn'}
DISABLED = CTI_OFF | {0x10a0f000, 0x10a00000}
QMI_IDS = {'turing-qmi': 13, 'audio-qmi': 5, 'modem0-qmi': 2, 'modem2-qmi': 11}
ETMS = {'turing-etm0': (38, 39), 'modem-etm0': (36, 37), 'modem2-etm0': (39,), 'audio_etm0': (40, 41)}
DUMMY = ('modem_diag', 'gladiator', 'lpass-stm', 'tpdm@10b34000', 'tpdm@10b46000',
         'tpdm@10b52000', 'tpdm@10b54000', 'dummy-eud')
EXTERNAL = {f'etm@{addr:x}': 'arm,coresight-etm4x-sysreg' for addr in
            (0x12c21000, 0x12d21000, 0x12e21000, 0x12f21000, 0x13021000, 0x13121000,
             0x13521000, 0x13621000)}
EXTERNAL.update({f'qcom,gpu-coresight-{c}': f'qcom,gpu-coresight-{c}' for c in ('gx', 'cx')})


def _bindings(ref):
    """Required matching, clock and sink resources. Vendor tuning is outside this inventory."""
    apb = {'clocks': ref[AOSS], 'clock-names': b'apb_pclk\0'}
    for kind, addresses in BASES.items():
        for addr in addresses:
            unit = f'{kind}@{addr:x}'
            size = {0x10b80000: 0x3400, 0x109ab000: 0x4200}.get(addr, 0x1000)
            props = {**apb, 'compatible': PRIME + b'\0', 'reg': words(addr, size)}
            if kind == 'cti':
                props['compatible'] = b'arm,coresight-cti\0arm,primecell\0'
            if kind == 'trace_noc':
                unit = 'tn@0x10a00000' if addr == 0x10a00000 else f'{NOC_NAMES[addr]}@{addr:x}'
                props['qcom,trace-noc-v2' if unit.startswith('tn@') else 'qcom,interconnect-trace-noc'] = b''
            if kind != 'cti':
                regname = 'traceNoc' if kind == 'trace_noc' else kind
                props['reg-names'] = (regname + '-base\0').encode()
            if addr in DISABLED:
                props['status'] = b'disabled\0'
            if addr == 0x10010000:
                props.update({'qcom,cti-gpio-trigout': words(16), 'pinctrl-0': ref[TRIG],
                              'pinctrl-names': b'cti-trigout-pctrl\0'})
            cluster = {0x134: PD[0], 0x13d: PD[1]}.get(addr >> 20)
            if cluster:
                props['power-domains'] = ref[cluster]
            if cluster or addr >> 20 == 0x121 or kind == 'stm':
                props['clocks'] += ref[ATCLK] + words(0)
                props['clock-names'] += b'atclk\0'
                if kind != 'stm':
                    props['qcom,atclk-dependence'] = b''
            if kind == 'stm':
                props['reg'] += words(0x37280000, 0x180000)
                props['reg-names'] += b'stm-stimulus-base\0'
                props['atid'] = words(16)
            if addr in (0x10048000, 0x1004f000):
                first = addr == 0x10048000
                props.update({'iommus': ref[SMMU] + words(0x4e0 if first else 0x500, 0),
                              'dma-coherent': b'', 'arm,scatter-gather': b'', 'coresight-csr': ref[CSR],
                              'csr-atid-offset': words(248 if first else 264),
                              'csr-irqctrl-offset': words(108 if first else 112),
                              'interrupts': words(0, 738 if first else 737, 1),
                              'interrupt-names': b'byte-cntr-irq\0'})
                if first:
                    props.update({'qcom,sw-usb': b'', 'qcom,iommu-dma': b'bypass\0'})
            yield unit, kind, props
    for unit, number in QMI_IDS.items():
        yield unit, 'qmi', {'qcom,inst-id': words(number)}
    for unit, ids in ETMS.items():
        props = {'qcom,atid-num': words(len(ids)), 'atid': words(*ids)}
        if unit == 'modem-etm0':
            props['qcom,secure-component'] = b''
        yield unit, 'remote_etm', props
    for unit in DUMMY:
        yield unit, 'dummy', {'status': b'disabled\0'} if unit == 'tpdm@10b54000' else {}
    for i in range(8):
        yield 'uetm' + str(i), 'uetm', {'cluster': words(i >= 6), 'core': words(i if i < 6 else i - 6)}
    for i in range(2):
        yield 'uc_uetm' + str(i), 'uetm', {'cluster': words(i), 'qcom,uncore_uetm': b''}
    yield 'tmc-modem', 'tmc_sec', {
        **apb, 'real-name': b'coresight-tmc-etr1\0', 'qdss,buffer-size': words(0x2000000),
        'qcom,secure-component': b'', 'memory-region': ref[BUFFER], 'coresight-csr': ref[CSR],
        'csr-atid-offset': words(264), 'csr-irqctrl-offset': words(112)}


def _match(props):
    comps = props.get('compatible', b'').rstrip(b'\0').lower().split(b'\0')
    matches = [kind for kind, names in INTERNAL.items() for c in names if c.encode() in comps]
    if PRIME in comps:
        if len(props.get(PID, b'')) != 4:
            raise ValueError('invalid endpoint AMBA peripheral ID')
        pid = int.from_bytes(props[PID], 'big')
        matches.extend(k for k, (mask, ids) in AMBA.items() if pid & mask in ids)
    if matches == ['cti'] and comps == [b'arm,coresight-cti', PRIME]:
        return 'cti'
    if matches and (len(matches) != 1 or len(comps) != 1):
        raise ValueError('ambiguous CoreSight endpoint binding')
    return matches[0] if matches else None


# Each row lists sources in *input* port order. '-' is a hole, ':1' is
# source output 1. Use reg (default 0), e.g. funnel@1080c000/in-ports/port@3
# has no reg. Keep both one-way links from the shipping tree explicit.
INPUTS = {
    'TN@10b80000': 'tpdm@10bb4000',
    'TN@10d00000': ('- - - - - - gladiator - tpdm@10f80000 tpdm@10f82000 tpdm@10f84000 '
                    'tpdm@10f83000 tpdm@10f85000 tpdm@10d04000 tpdm@10d03000 tpdm@10d06000 tpdm@10d08000'),
    'audio-qmi': 'audio_etm0:1 lpass-stm:1 tpdm@10b46000:1 tpdm@10b52000:1 tpdm@10b54000:1 tpdm@10b34000:1',
    'dummy-eud': 'replicator@10b06000:1',
    'etr1-replicator': 'replicator@1004e000:1',
    'funnel@10041000': 'tn@109ab000 - - - - - tpda@10004000 stm@10002000',
    'funnel@10804000': 'tpda@10803000 modem2-etm0 - funnel@1080c000',
    'funnel@1080c000': 'tpdm@1080d000 funnel@1080d000 modem_diag',
    'funnel@1080d000': 'modem-etm0',
    'funnel@10832000': 'tpdm@10830000',
    'funnel@10883000': 'tpdm@10880000',
    'funnel@10902000': 'tpdm@10900000 funnel@10963000',
    'funnel@10940000': '- - - turing-etm0',
    'funnel@10963000': 'qcom,gpu-coresight-gx qcom,gpu-coresight-cx',
    'funnel@10987000': 'tpda@10986000 - - - funnel@10940000',
    'funnel@109c2000': 'tpdm@109c0000',
    'funnel@10b04000': '- - - tpdm@10b34000 - funnel@10b44000 tpda@10b08000 funnel@10041000',
    'funnel@10b44000': 'audio_etm0 - - - - - - funnel@10b50000',
    'funnel@10b50000': 'lpass-stm tpdm@10b46000 - - tpdm@10b52000 tpdm@10b54000',
    'funnel@10c09000': 'tpda@10c08000 tpdm@10c61000',
    'funnel@10c39000': 'tpda@10c38000 funnel@10902000:1',
    'funnel@10cc5000': 'tpda@10cc4000',
    'funnel@12080000': 'tmc@13409000 tmc@13d09000 - - - tpda@12196000',
    'modem0-qmi': 'modem-etm0:1 tmc-modem',
    'modem2-qmi': 'modem2-etm0:1',
    'replicator@10046000': 'replicator@10b06000',
    'replicator@1004e000': 'replicator@10046000',
    'replicator@10b06000': 'tmc@10b05000',
    'tmc-modem': 'etr1-replicator',
    'tmc@10048000': 'replicator@1004e000',
    'tmc@1004f000': 'etr1-replicator:1',
    'tmc@10b05000': 'funnel@10b04000',
    'tn@0x10a00000': '- - - - tpda@10a0f000 tpdm@10a04000',
    'tn@109ab000': ('- - - - tpda@10851000 - - - tpda@10c71000 funnel@10883000 - tn@0x10a00000 '
                    'funnel@10cc5000 funnel@10804000 funnel@10c09000 funnel@10c39000 funnel@10987000 '
                    'tpdm@1082c000 tpdm@10841000 tpdm@109d0000 tpdm@10840000 tpdm@10c22000 tpdm@10c20000 '
                    'tpdm@10c21000 tpdm@10c23000 tpdm@109a5000 tpdm@109a6000 tpdm@109a7000 tpdm@109a4000 '
                    'tpdm@109a3000 tpdm@109a8000 tpdm@109a9000 tpdm@109aa000 funnel@12080000 TN@10d00000 '
                    'TN@10b80000 traceNoc@10ba0000'),
    'tpda@10004000': 'tpdm@10003000 tpdm@1000f000',
    'tpda@10803000': 'tpdm@10800000 tpdm@10801000',
    'tpda@10851000': 'tpdm@1084e000 tpdm@1084f00 tpdm@10850000',
    'tpda@10986000': 'tpdm@10980000 tpdm@10981000 tpdm@10982000 tpdm@10983000 tpdm@10984000',
    'tpda@10a0f000': 'tpdm@10a0e000',
    'tpda@10b08000': 'tpdm@10b09000 tpdm@10b0a000 tpdm@10b0b000 tpdm@10b0c000 tpdm@10b0d000',
    'tpda@10c08000': 'funnel@10832000 funnel@109c2000 funnel@10c09000 funnel@10c09000:1',
    'tpda@10c38000': 'funnel@10902000',
    'tpda@10c71000': 'tpdm@10c70000',
    'tpda@10cc4000': 'tpdm@10cc9000 tpdm@10cc0000 tpdm@10cc1000',
    'tpda@12196000': ('tpdm@1218f000 tpdm@12190000 tpdm@1218a000 tpdm@1218b000 tpdm@1218c000 tpdm@1218d000 '
                      'tpdm@1218e000 tpdm@12181000 tpdm@12183000 tpdm@12185000 tpdm@12187000 tpdm@12194000'),
    'traceNoc@10ba0000': 'tpdm@10ba4000',
    'turing-qmi': 'turing-etm0:1',
}


def _links():
    inputs = INPUTS.copy()
    for cluster, base, start, count in ((0, 0x13400000, 0, 6), (1, 0x13d00000, 6, 2)):
        inputs[f'tmc@{base + 0x8000:x}'] = f'uc_uetm{cluster}'
        inputs[f'tmc@{base + 0x9000:x}'] = f'funnel@{base + 0x1000:x}'
        inputs[f'replicator@{base + 0xa000:x}'] = f'tmc@{base + 0x8000:x}'
        inputs[f'funnel@{base + 0x1000:x}'] = f'- replicator@{base + 0xa000:x} funnel@{base + 0x81000:x}'
        reps = []
        for i in range(count):
            cpu = start + i
            inputs[f'funnel-etm{cpu}'] = f'{tuple(EXTERNAL)[cpu]} uetm{cpu}'
            rep = f'replicator@{base + 0x90000 + 0x10000 * i:x}'
            inputs[rep] = f'funnel-etm{cpu}'
            reps.append(rep)
        inputs[f'funnel@{base + 0x81000:x}'] = ' '.join(reps)
    result = {}
    for sink, sources in inputs.items():
        for i, name in enumerate(sources.split()):
            if name == '-':
                continue
            src, _, out = name.partition(':')
            tx, rx = (src, 'out', int(out or 0)), (sink, 'in', i)
            result[rx] = tx
            if rx != ('tpda@10c08000', 'in', 2):
                result[tx] = rx
    result['tpdm@10c60000', 'out', 0] = ('funnel@10c09000', 'in', 0)
    return result


def _enabled(props):
    return props.get('status', b'okay\0') in (b'okay\0', b'ok\0')


def _handles(nodes):
    owners = {}
    for path, props in nodes.items():
        for key in trace.HANDLES:
            if key not in props:
                continue
            value = props[key]
            if (len(value) != 4 or value in (words(0), words(0xffffffff))
                    or value != props.get('phandle') or owners.setdefault(value, path) != path):
                raise ValueError('ambiguous endpoint handle: ' + path)
    return owners


def _graph(nodes, kinds, owners):
    expected, ports, remotes = _links(), {}, {}
    disabled_selectors = 0
    for path, props in nodes.items():
        if '/out-ports/' not in path and '/in-ports/' not in path:
            continue
        if not path.endswith('/endpoint') and 'remote-endpoint' not in props:
            continue
        port = path.rsplit('/', 1)[0]
        group = port.rsplit('/', 1)[0]
        parent, direction = group.rsplit('/', 1)
        unit = parent.removeprefix('/soc/')
        number = nodes.get(port, {}).get('reg', words(0))
        key = (unit, direction.removesuffix('-ports'), int.from_bytes(number, 'big'))
        if (len(number) != 4 or key not in expected or key in ports or unit not in kinds
                or not all(p in nodes and _enabled(nodes[p]) for p in (group, port, path))
                or 'phandle' not in props or 'remote-endpoint' not in props):
            raise ValueError('bad CoreSight graph port: ' + path)
        source = nodes['/soc/tpdm@10900000'].get('phandle') if key == ('funnel@10902000', 'out', 0) else None
        if props.get('source') != source or ('source' in props) != (key == ('funnel@10902000', 'out', 0)):
            raise ValueError('changed trace source selection: ' + path)
        if source is not None:
            disabled_selectors += not _enabled(nodes[owners[source]])
        ports[key] = path
        remotes[key] = owners.get(props['remote-endpoint'])
    if ports.keys() != expected.keys():
        raise ValueError('missing CoreSight graph port')
    targets, enabled, external, asymmetric = Counter(), [], 0, 0
    for key, dest in expected.items():
        if remotes[key] != ports[dest]:
            raise ValueError('changed CoreSight graph endpoint: ' + ports[key])
        asymmetric += expected[dest] != key
        src, direction, _ = key
        sink = dest[0]
        if direction == 'out' and _enabled(nodes['/soc/' + src]):
            if not _enabled(nodes['/soc/' + sink]) or expected[dest] != key:
                raise ValueError('inactive or one-way trace target: ' + ports[key])
            enabled.append((src, sink))
            external += src in EXTERNAL
            if kinds[sink] in (*AMBA, *INTERNAL):
                targets['coresight_' + kinds[sink]] += 1
    pairs = set(enabled)
    return {'outputs': len(ports) // 2, 'enabled_outputs': len(enabled),
            'external_inputs': external, 'target_counts': dict(sorted(targets.items())),
            'one_way_references': asymmetric, 'two_node_loops': sum((y, x) in pairs for x, y in pairs) // 2,
            'disabled_source_selectors': disabled_selectors}


def check_endpoints(nodes):
    """Verify endpoint candidates and directed connections, independently of phandle numbering."""
    trace.check_trace(nodes)
    owners = _handles(nodes)
    providers = {
        SMMU: {'compatible': b'qcom,qsmmu-v500\0', '#iommu-cells': words(2)},
        BUFFER: {'compatible': b'shared-dma-pool\0', 'reg': words(0, 0x82800000, 0, 0x2000000),
                 'reusable': b''},
        TRIG + '/mux': {'pins': b'gpio73\0', 'function': b'qdss_cti\0'},
        TRIG + '/config': {'pins': b'gpio78\0', 'drive-strength': words(2), 'bias-disable': b''},
        TRIG: {}, TRIG.rsplit('/', 1)[0]: {}, '/reserved-memory': {}, CSR: {},
    }
    for path, values in providers.items():
        if (path not in nodes or not _enabled(nodes[path])
                or any(nodes[path].get(k) != v for k, v in values.items())):
            raise ValueError('missing or changed CoreSight provider: ' + path)
    ref = {p: nodes[p].get('phandle') for p in (AOSS, ATCLK, *PD, TRIG, SMMU, BUFFER, CSR)}
    if None in ref.values():
        raise ValueError('missing endpoint supplier handle')
    expected = {'/soc/' + unit: (kind, props) for unit, kind, props in _bindings(ref)}
    kinds, names, counts = {}, set(), {}
    for path, props in nodes.items():
        if 'compatible' not in props and 'coresight-name' not in props:
            continue
        kind = _match(props)
        if not kind and 'coresight-name' not in props:
            continue
        name = props.get('coresight-name', b'')
        if len(name) < 2 or not name.endswith(b'\0') or name in names or b'\0' in name[:-1]:
            raise ValueError('missing or duplicate endpoint name: ' + path)
        names.add(name)
        unit = path.removeprefix('/soc/')
        if kind:
            driver, required = expected.pop(path, (None, {}))
            if driver != kind:
                raise ValueError('unexpected CoreSight endpoint: ' + path)
            if kind in AMBA:
                mask, ids = AMBA[kind]
                if int.from_bytes(props[PID], 'big') & mask != (0xbb922 if kind == 'cti' else ids[0]):
                    raise ValueError('changed board peripheral ID: ' + path)
            else:
                required['compatible'] = (INTERNAL[kind][int(unit == 'dummy-eud')] + '\0').encode()
            disabled = 'status' in required
            if (not disabled and not _enabled(props)) or any(props.get(k) != v for k, v in required.items()):
                raise ValueError('changed CoreSight endpoint resource or status: ' + path)
            for prop in ('qcom,secure-component', 'coresight-csr', 'memory-region', 'clocks', 'power-domains',
                         'qcom,atclk-dependence', 'qcom,sw-usb', 'qcom,iommu-dma', 'qcom,uncore_uetm', 'core'):
                if prop in props and prop not in required:
                    raise ValueError('unexpected endpoint property: ' + path + ' ' + prop)
            bucket = 'primecell' if kind in AMBA else 'internal_of'
            row = counts.setdefault('coresight_' + kind, {bucket: 0, 'disabled': 0})
            row['disabled' if disabled else bucket] += 1
        elif unit in EXTERNAL and props.get('compatible') == (EXTERNAL[unit] + '\0').encode() and _enabled(props):
            kind = 'external'
        else:
            binding = trace.match_trace(props)
            if not binding:
                raise ValueError('unknown CoreSight graph node: ' + path)
            kind = binding[0]
        kinds[unit] = kind
    if expected:
        raise ValueError('missing CoreSight endpoint: ' + min(expected))
    if nodes['/soc/tmc@1004f000']['coresight-name'] != nodes['/soc/tmc-modem']['real-name']:
        raise ValueError('secure ETR target mismatch')
    return {'drivers': dict(sorted(counts.items())), 'graph': _graph(nodes, kinds, owners),
            'cti_mux_config_differences': int(nodes[TRIG + '/mux']['pins'] != nodes[TRIG + '/config']['pins']),
            'hardware_verified': False}


def check_endpoint_rejections(nodes):
    """Reject malformed variants without changing supplied trees."""
    check_endpoints(nodes)
    out = '/soc/etr1-replicator/out-ports/port@1/endpoint'
    sink = '/soc/tmc@1004f000/in-ports/port/endpoint'
    secure = '/soc/tmc-modem'
    tpda = '/soc/tpda@12196000'
    cases = [(p, 'status', b'disabled\0') for p in (
        SMMU, BUFFER, TRIG, tpda, '/soc/cti@10010000', '/soc/stm@10002000', secure, '/soc/turing-qmi',
        '/soc/tgu@10b0e000', '/soc/uetm6', '/soc/tn@109ab000', '/soc/dummy-eud', '/soc/modem-etm0',
        '/soc/tmc@1004f000', '/soc/etm@12c21000', out, sink)]
    cases += [(p, 'status', b'okay\0') for p in (
        '/soc/tpdm@10b54000', '/soc/cti@10813000', '/soc/tpda@10a0f000', '/soc/tn@0x10a00000')]
    cases += [
        ('/soc/cti@10010000', PID, words(0xbb906)), ('/soc/tgu@10b0e000', PID, words(0xbb969)),
        ('/soc/tn@109ab000', PID, words(0xf0d00)), (tpda, PID, words(0xbb969, 0)),
        (tpda, 'clocks', nodes[AOSS]['phandle']), ('/soc/tmc@13408000', 'power-domains', nodes[PD[1]]['phandle']),
        ('/soc/dummy-eud', 'compatible', b'arm,coresight-dummy-source\0'),
        ('/soc/turing-qmi', 'qcom,inst-id', words(5)), ('/soc/uetm6', 'cluster', words(0)),
        ('/soc/modem-etm0', 'qcom,secure-component', words(0)), (secure, 'qdss,buffer-size', words(0)),
        (secure, 'memory-region', nodes[CSR]['phandle']), (secure, 'real-name', b'coresight-tmc-etr\0'),
        (secure, 'coresight-csr', nodes[SMMU]['phandle']), (TRIG + '/mux', 'pins', b'gpio78\0'),
        ('/soc/tmc@1004f000', 'iommus', nodes[SMMU]['phandle'] + words(0x4e0, 0)),
        ('/soc/unknown', 'compatible', b'qcom,coresight-qmi\0'),
        (out, 'remote-endpoint', nodes[secure + '/in-ports/port/endpoint']['phandle']),
        (sink, 'remote-endpoint', nodes[out.replace('port@1', 'port@0')]['phandle']),
        ('/soc/tpda@10c08000/in-ports/port@2/endpoint', 'remote-endpoint', nodes[out]['phandle']),
        ('/soc/funnel@10902000/out-ports/port@0/endpoint', 'source', nodes[CSR]['phandle']),
        (out.rsplit('/', 1)[0], 'reg', words(0)), ('/soc/unknown', 'phandle', nodes[sink]['phandle']),
    ]
    for path, key, value in cases:
        trial = {**nodes, path: {**nodes.get(path, {}), key: value}}
        try:
            check_endpoints(trial)
        except ValueError:
            continue
        raise AssertionError('accepted invalid endpoint: ' + path + ' ' + key)
    return len(cases)
