# SPDX-License-Identifier: GPL-2.0-only
"""Read-only Sun/Sunp CoreSight binding inventory. No driver activation or register access."""
from pathlib import Path
import re
import struct

# Kernel drivers/hwtracing/coresight/{coresight-*.c,coresight-priv.h}.
# TPDM deliberately uses an 18-bit mask, not the usual CoreSight 20 bits.
AMBA = {
    'funnel': (0xfffff, (0xbb908, 0xbb9eb)),
    'replicator': (0xfffff, (0xbb909, 0xbb9ec)),
    'tpdm': (0x3ffff, (0x3b968,)),
}
STATIC = {
    b'arm,coresight-static-funnel': 'funnel',
    b'arm,coresight-static-replicator': 'replicator',
    b'arm,coresight-replicator': 'replicator',
    b'qcom,coresight-static-tpdm': 'tpdm',
}
CSR = b'qcom,coresight-csr'
PRIME = b'arm,primecell'
PID = 'arm,primecell-periphid'
AOSS = '/soc/power-controller@c300000'
IPCC = '/soc/qcom,ipcc@406000'
SCMI = '/soc/qcom,scmi'
ATCLK = SCMI + '/protocol@14'
CPUCP = '/soc/qcom,cpucp@0x17830000'
SRAM = '/soc/mmio-sram@0x17b4e000'
TX, RX = (SRAM + '/scmi-shmem@' + i for i in '01')
PSCI = '/soc/psci'
PD = tuple(PSCI + '/cluster-pd' + i for i in '012')
PROVIDERS = (AOSS, IPCC, ATCLK, CPUCP, TX, RX, *PD)
HANDLES = ('phandle', 'linux,phandle', 'ibm,phandle')

# All four merged profiles share this inventory. Use actual reg addresses:
# the deployed unit name tpdm@1084f00 omits the last zero.
STATIC_PATHS = {
    'funnel': tuple('funnel-etm' + str(i) for i in range(8)) + ('funnel@10b50000', 'funnel@10b44000'),
    'replicator': ('etr1-replicator',),
    'tpdm': ('tpdm@10981000', 'tpdm@10982000', 'tpdm@10801000', 'tpdm@1080d000'),
}
DISABLED = {
    0x10830000, 0x10840000, 0x10880000, 0x10900000, 0x10983000, 0x10984000,
    0x109a8000, 0x109a9000, 0x109aa000, 0x10a04000, 0x10a0e000, 0x10bb4000,
    0x10c20000, 0x10c21000, 0x10c22000, 0x10c23000, 0x10c60000, 0x10c61000,
    0x10c70000, 0x10cc0000, 0x10cc9000, 0x10d03000, 0x10d04000, 0x10f80000,
}
BASES = {
    'funnel': {
        0x10041000, 0x10804000, 0x1080c000, 0x1080d000, 0x10832000, 0x10883000,
        0x10902000, 0x10940000, 0x10963000, 0x10987000, 0x109c2000, 0x10b04000,
        0x10c09000, 0x10c39000, 0x10cc5000, 0x12080000, 0x13401000, 0x13481000,
        0x13d01000, 0x13d81000,
    },
    'replicator': {
        0x10046000, 0x1004e000, 0x10b06000, 0x1340a000, 0x13490000, 0x134a0000,
        0x134b0000, 0x134c0000, 0x134d0000, 0x134e0000, 0x13d0a000, 0x13d90000, 0x13da0000,
    },
    'tpdm': DISABLED | {
        0x10003000, 0x1000f000, 0x10800000, 0x1082c000, 0x10841000, 0x1084e000,
        0x1084f000, 0x10850000, 0x10980000, 0x109a3000, 0x109a4000, 0x109a5000,
        0x109a6000, 0x109a7000, 0x109c0000, 0x109d0000, 0x10b09000, 0x10b0a000,
        0x10b0b000, 0x10b0c000, 0x10b0d000, 0x10ba4000, 0x10cc1000, 0x10d06000,
        0x10d08000, 0x10f82000, 0x10f83000, 0x10f84000, 0x10f85000, 0x12181000,
        0x12183000, 0x12185000, 0x12187000, 0x1218a000, 0x1218b000, 0x1218c000,
        0x1218d000, 0x1218e000, 0x1218f000, 0x12190000, 0x12194000,
    },
}
DUPLICATE = {0x10940000: 0x10987000, 0x1080d000: 0x1080c000}
HW_CHECK = {0x10003000, 0x10cc0000, 0x10cc1000}


def words(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def check_trace_driver_ids(kernel):
    """Cross-check the pinned masks and platform aliases against the paired kernel."""
    root = Path(kernel) / 'drivers/hwtracing/coresight'
    header = (root / 'coresight-priv.h').read_text().replace('\\\n', ' ')
    match = re.search(r'#define\s+CS_AMBA_ID\(pid\)\s*\{\s*\.id\s*=\s*pid,\s*'
                      r'\.mask\s*=\s*(0x[0-9a-fA-F]+)', header)
    if not match:
        raise ValueError('missing CS_AMBA_ID mask')
    for kind, (mask, ids) in AMBA.items():
        src = (root / ('coresight-' + kind + '.c')).read_text()
        src = re.sub(r'/\*.*?\*/|//[^\n]*', '', src, flags=re.S)
        label = ('dynamic_' if kind != 'tpdm' else '') + kind + '_ids'
        table = re.search(r'\b' + label + r'\s*\[\]\s*=\s*\{(.*?)\n\};', src, re.S)
        of = re.search(r'static_' + kind + r'_match\s*\[\]\s*=\s*\{(.*?)\n\};', src, re.S)
        if not table or not of or not re.search(r'\.id_table\s*=\s*' + label + r'\b', src):
            raise ValueError('unrecognized driver tables: ' + kind)
        values = table[1]
        if kind == 'replicator':
            rows = [(int(i, 0), int(match[1], 0)) for i in re.findall(r'CS_AMBA_ID\((\w+)\)', values)]
        else:
            rows = [(int(i, 0), int(m, 0)) for i, m in
                    re.findall(r'\.id\s*=\s*(\w+),\s*\.mask\s*=\s*(\w+)', values)]
        aliases = re.findall(r'\.compatible\s*=\s*"([^"]+)"', of[1])
        if (rows != [(i, mask) for i in ids] or
                sorted(aliases) != sorted(a.decode() for a, k in STATIC.items() if k == kind)):
            raise ValueError('changed CoreSight match table: ' + kind)


def match_trace(props):
    """Classify one binding. Disabled nodes are counted separately by check_trace."""
    kinds = props.get('compatible', b'').rstrip(b'\0').lower().split(b'\0')
    found = [(STATIC[k], 'static') for k in kinds if k in STATIC]
    if CSR in kinds:
        found.append(('csr', 'static'))
    if PRIME in kinds:
        if found or len(props.get(PID, b'')) != 4:
            raise ValueError('mixed binding or missing AMBA peripheral ID')
        pid = int.from_bytes(props[PID], 'big')
        found = [(kind, 'primecell') for kind, (mask, ids) in AMBA.items() if pid & mask in ids]
    if len(found) > 1 or (found and len(kinds) != 1):
        raise ValueError('ambiguous CoreSight binding')
    return found[0] if found else None


def _providers(ref):
    return {
        '/': {'#address-cells': words(2), '#size-cells': words(2)},
        '/soc': {'compatible': b'simple-bus\0', '#address-cells': words(1),
                 '#size-cells': words(1), 'ranges': words(0, 0, 0, 0xffffffff)},
        IPCC: {'compatible': b'qcom,ipcc\0', '#mbox-cells': words(2), 'reg': words(0x406000, 0x1000)},
        AOSS: {'compatible': b'qcom,aoss-qmp\0', '#clock-cells': words(0),
               'reg': words(0xc300000, 0x400), 'mboxes': ref[IPCC] + words(0, 0)},
        CPUCP: {'compatible': b'qcom,cpucp-v2\0', '#mbox-cells': words(1),
                'reg': words(0x16430000, 0x4c08, 0x17830000, 0x300)},
        SRAM: {'compatible': b'mmio-sram\0', 'reg': words(0, 0x17b4e000, 0, 0x400)},
        TX: {'compatible': b'arm,scmi-shmem\0', 'reg': words(0, 0x17b4e000, 0, 0x200)},
        RX: {'compatible': b'arm,scmi-shmem\0', 'reg': words(0, 0x17b4e200, 0, 0x200)},
        SCMI: {'compatible': b'arm,scmi\0', 'mbox-names': b'tx\0rx\0',
               'mboxes': ref[CPUCP] + words(0) + ref[CPUCP] + words(2),
               'shmem': ref[TX] + ref[RX]},
        ATCLK: {'#clock-cells': words(1), 'reg': words(0x14)},
        PSCI: {'compatible': b'arm,psci-1.0\0', 'method': b'smc\0'},
        PD[0]: {'#power-domain-cells': words(0), 'power-domains': ref[PD[2]]},
        PD[1]: {'#power-domain-cells': words(0), 'power-domains': ref[PD[2]]},
        PD[2]: {'#power-domain-cells': words(0)},
    }


def _resources(ref):
    for kind, names in STATIC_PATHS.items():
        prefix = 'qcom' if kind == 'tpdm' else 'arm'
        for name in names:
            yield '/soc/' + name, {'compatible': f'{prefix},coresight-static-{kind}\0'.encode()}
    for kind, addresses in BASES.items():
        for addr in addresses:
            unit = 0x1084f00 if addr == 0x1084f000 else addr
            props = {'compatible': PRIME + b'\0', 'reg': words(addr, 0x1000),
                     'reg-names': (kind + '-base\0').encode(),
                     'clocks': ref[AOSS], 'clock-names': b'apb_pclk\0'}
            if addr in DISABLED:
                props['status'] = b'disabled\0'
            if addr in DUPLICATE:
                props['qcom,duplicate-funnel'] = b''
                props['reg-names'] = b'funnel-base-dummy\0funnel-base-real\0'
                props['reg'] += words(DUPLICATE[addr], 0x1000)
            cluster = {0x134: PD[0], 0x13d: PD[1]}.get(addr >> 20)
            if cluster:
                props['power-domains'] = ref[cluster]
            if cluster or addr == 0x12080000 or addr >> 20 == 0x121:
                props['clocks'] += ref[ATCLK] + words(0)
                props['clock-names'] += b'atclk\0'
                props['qcom,atclk-dependence'] = b''
            if kind == 'replicator' and (cluster or addr == 0x10b06000):
                props['qcom,replicator-loses-context'] = b''
            if addr in HW_CHECK:
                props['qcom,hw-enable-check'] = b''
            yield f'/soc/{kind}@{unit:x}', props
    yield '/soc/csr@10001000', {
        'compatible': CSR + b'\0', 'reg': words(0x10001000, 0x1000), 'reg-names': b'csr-base\0',
        'qcom,blk-size': words(1), 'qcom,hwctrl-set-support': b'', 'qcom,set-byte-cntr-support': b''}
    yield '/soc/csr@10b11000', {
        'compatible': CSR + b'\0', 'reg': words(0x10b11000, 0x1000, 0x10b110f8, 0x78),
        'reg-names': b'csr-base\0msr-base\0', 'qcom,blk-size': words(1),
        'qcom,timestamp-support': b'', 'qcom,msr-support': b'',
        'clocks': ref[AOSS], 'clock-names': b'apb_pclk\0'}


def check_trace(nodes):
    """Report DT candidates only. Do not infer SCM approval, runtime binding or a complete trace route."""
    ref = {p: nodes.get(p, {}).get('phandle', b'') for p in PROVIDERS}
    if (any(len(v) != 4 or v in (bytes(4), b'\xff' * 4) for v in ref.values()) or
            len(set(ref.values())) != len(PROVIDERS)):
        raise ValueError('invalid trace provider handles')
    for path, expected in _providers(ref).items():
        props = nodes.get(path, {})
        if (props.get('status', b'okay\0') not in (b'okay\0', b'ok\0') or
                any(props.get(k) != v for k, v in expected.items())):
            raise ValueError('missing, disabled or wrong trace provider: ' + path)

    expected = dict(_resources(ref))
    result = {'coresight_' + k: {'static': 0, 'primecell': 0, 'disabled_primecell': 0} for k in AMBA}
    names = set()
    csr_count = atclk_count = pd_count = duplicate_count = scm_count = 0
    owners = {v: k for k, v in ref.items()}
    for path, props in nodes.items():
        for key in HANDLES:
            if key in props and ((path in ref and props[key] != ref[path]) or
                                 owners.get(props[key][:4], path) != path):
                raise ValueError('ambiguous trace provider handle: ' + path)
        binding = match_trace(props)
        if not binding:
            continue
        kind, bus = binding
        required = expected.pop(path, None)
        if not required or (not path.startswith('/soc/' + kind) and path != '/soc/etr1-replicator'):
            raise ValueError('unexpected trace binding: ' + path)
        name = props.get('coresight-name', b'')
        if not name.endswith(b'\0') or len(name) < 2 or name in names or b'\0' in name[:-1]:
            raise ValueError('invalid or duplicate trace name: ' + path)
        names.add(name)
        actual = {k: v for k, v in props.items() if k not in HANDLES and k != 'coresight-name'}
        if actual.get('status') in (b'okay\0', b'ok\0'):
            del actual['status']
        if bus == 'primecell':
            del actual[PID]
        if actual != required:
            raise ValueError('incorrect trace resources or status: ' + path)
        if kind == 'csr':
            csr_count += 1
            continue
        disabled = 'status' in required
        key = 'disabled_primecell' if disabled else bus
        result['coresight_' + kind][key] += 1
        if not disabled:
            atclk_count += 'qcom,atclk-dependence' in props
            pd_count += 'power-domains' in props
            duplicate_count += 'qcom,duplicate-funnel' in props
            scm_count += 'qcom,hw-enable-check' in props
    if expected:
        raise ValueError('missing trace binding: ' + min(expected))
    return {'drivers': result, 'csr_nodes': csr_count, 'atclk_nodes': atclk_count,
            'power_domain_nodes': pd_count, 'duplicate_funnels': duplicate_count,
            'active_scm_checks': scm_count, 'hardware_verified': False}


def check_trace_rejections(nodes):
    """Check independent malformed configurations without modifying source trees."""
    check_trace(nodes)
    af = '/soc/funnel@10940000'
    ar = '/soc/replicator@13490000'
    at = '/soc/tpdm@1218f000'
    extra = '/soc/extra'
    providers = _providers({k: nodes[k]['phandle'] for k in PROVIDERS})
    active = (*providers, af, ar, at, '/soc/funnel-etm6', '/soc/etr1-replicator',
              '/soc/tpdm@10981000', '/soc/csr@10001000', '/soc/csr@10b11000')
    cases = [(p, 'status', b'disabled\0') for p in active]
    cases += [(p, 'status', b'okay\0') for p in ('/soc/tpdm@10cc0000', '/soc/tpdm@10900000')]
    cases += [
        (af, PID, words(0xbb909)), (ar, PID, words(0xbb908)), (at, PID, words(0xbb900)),
        (at, PID, words(0xbb968, 1)), (at, 'compatible', b'arm,coresight-static-funnel\0'),
        (af, 'qcom,duplicate-funnel', words(1)), (af, 'reg', words(0x10940000, 0x1000)),
        (ar, 'power-domains', nodes[PD[1]]['phandle']), (ar, 'qcom,replicator-loses-context', words(1)),
        (at, 'clocks', nodes[AOSS]['phandle']), (at, 'clock-names', b'atclk\0apb_pclk\0'),
        (ATCLK, '#clock-cells', words(0)), (AOSS, '#clock-cells', words(1)),
        (SCMI, 'shmem', nodes[RX]['phandle'] + nodes[TX]['phandle']),
        ('/soc/tpdm@10003000', 'qcom,hw-enable-check', words(0)),
        ('/soc/csr@10b11000', 'reg', words(0x10b11000, 0x1000)),
        ('/soc/funnel-etm0', 'reg', words(0, 0x1000)), (extra, 'compatible', CSR + b'\0'),
        (extra, 'compatible', b'other\0arm,coresight-static-funnel\0'),
    ]
    cases += [(extra, k, nodes[ATCLK]['phandle']) for k in HANDLES]
    for path, key, value in cases:
        trial = {**nodes, path: {**nodes.get(path, {}), key: value}}
        try:
            check_trace(trial)
        except ValueError:
            continue
        raise AssertionError('accepted invalid trace configuration: ' + path + ' ' + key)
    return len(cases)
