# SPDX-License-Identifier: GPL-2.0-only
"""Check Annibale LLCC resources and the QDSS provider on a merged tree."""
import struct

LLCC = '/soc/cache-controller@24800000'
PERFMON = LLCC + '/llcc_perfmon'
SCID = LLCC + '/scid_heuristics'
AOSS = '/soc/power-controller@c300000'
IPCC = '/soc/qcom,ipcc@406000'
GIC = '/soc/interrupt-controller@16000000'
BINDINGS = {LLCC: b'qcom,sun-llcc', PERFMON: b'qcom,llcc-perfmon',
            SCID: b'qcom,scid-heuristics', AOSS: b'qcom,aoss-qmp',
            IPCC: b'qcom,ipcc', GIC: b'arm,gic-v3'}
BASES = (0x24800000, 0x25800000, 0x24c00000, 0x25c00000, 0x26800000, 0x26c00000)
REG_NAMES = (b'llcc0_base\0llcc1_base\0llcc2_base\0llcc3_base\0'
             b'llcc_broadcast_or_base\0llcc_broadcast_and_base\0')
HANDLES = ('phandle', 'linux,phandle', 'ibm,phandle')


def cells(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def check_llcc(nodes, *, bare=False):
    """Resolve the complete controller, monitor and mailbox path without writing DT data."""
    for path in ('/', '/soc', *BINDINGS):
        if path not in nodes or nodes[path].get('status', b'okay\0') not in (b'okay\0', b'ok\0'):
            raise ValueError('missing or disabled LLCC path: ' + path)
    for path, kind in BINDINGS.items():
        if nodes[path].get('compatible') != kind + b'\0':
            raise ValueError('wrong LLCC binding: ' + path)

    def require(path, **expected):
        for key, value in expected.items():
            if nodes[path].get(key) != value:
                raise ValueError('unexpected LLCC property: ' + path + ' ' + key)

    refs = {}
    for path in (AOSS, IPCC, GIC):
        handle = nodes[path].get('phandle', b'')
        if len(handle) != 4 or handle in (bytes(4), b'\xff' * 4) or handle in refs:
            raise ValueError('invalid LLCC provider phandle: ' + path)
        refs[handle] = path
    qmp, ipcc, gic = (nodes[path]['phandle'] for path in (AOSS, IPCC, GIC))

    require('/', **{'#address-cells': cells(2), '#size-cells': cells(2), 'interrupt-parent': gic})
    require('/soc', **{'#address-cells': cells(1), '#size-cells': cells(1),
                       'ranges': cells(0, 0, 0, 0xffffffff)})
    # Bare Sun bases inherit this from the root. The board overlay repeats it.
    if not bare or 'interrupt-parent' in nodes['/soc']:
        require('/soc', **{'interrupt-parent': gic})
    require(GIC, **{'interrupt-controller': b'', '#interrupt-cells': cells(3),
                    'reg': cells(0x16000000, 0x10000, 0x16080000, 0x200000)})
    require(IPCC, **{'reg': cells(0x406000, 0x1000), 'interrupt-controller': b'',
                     '#interrupt-cells': cells(3), '#mbox-cells': cells(2),
                     'interrupts': cells(0, 229, 4)})
    require(AOSS, **{'reg': cells(0xc300000, 0x400), '#clock-cells': cells(0),
                     'interrupt-parent': ipcc, 'interrupts': cells(0, 0, 1),
                     'mboxes': ipcc + cells(0, 0)})
    require(LLCC, **{'reg': b''.join(cells(addr, 0x200000) for addr in BASES),
                     'reg-names': REG_NAMES, 'interrupts': cells(0, 266, 4),
                     'cap-based-alloc-and-pwr-collapse': b''})
    # The board encodes <&aoss_qmp QDSS_CLK>. AOSS has zero argument
    # cells. The trailing zero is an empty slot, not a clock selector.
    require(PERFMON, **{'clock-names': b'qdss_clk\0', 'clocks': qmp + cells(0)})
    require(SCID, **{'qcom,heuristics-scid': cells(32), 'qcom,freq-threshold-idx': cells(11, 10),
                     'qcom,frequency-threshold-residency': cells(5000, 5000),
                     'qcom,scid-heuristics-enabled': b''})
    for path in (LLCC, IPCC, AOSS):
        if ('interrupts-extended' in nodes[path] or
                (path != AOSS and nodes[path].get('interrupt-parent', gic) != gic)):
            raise ValueError('wrong LLCC interrupt provider: ' + path)
    for path in (PERFMON, SCID):
        if {'reg', 'reg-names', 'assigned-clocks', 'assigned-clock-parents',
                'assigned-clock-rates'}.intersection(nodes[path]):
            raise ValueError('unexpected LLCC child resources: ' + path)

    # A second IPCC controller has the same binding on Sun. Match the
    # required one by path, register range and handle, not by alias alone.
    unique = {kind: path for path, kind in BINDINGS.items() if path != IPCC}
    # Check direct bus siblings only. Children in unrelated buses may
    # legitimately reuse local addresses, and GIC has a shared IRQ reader.
    owners = {**{base: LLCC for base in BASES}, 0xc300000: AOSS, 0x406000: IPCC}
    checked = {p.encode() + b'\0' for p in BINDINGS}
    aliases = [v for v in nodes.get('/aliases', {}).values() if v in checked]
    if len(set(aliases)) != len(aliases):
        raise ValueError('duplicate LLCC alias')
    for path, props in nodes.items():
        if 'reg' in props and path.startswith('/soc/') and path.count('/') == 2:
            data = props['reg']
            for start in range(0, len(data) - 3, 8):
                owner = owners.get(struct.unpack_from('>I', data, start)[0])
                if owner and owner != path:
                    raise ValueError('duplicate LLCC bus address: ' + path)
        if path.startswith(LLCC + '/') and path not in (PERFMON, SCID):
            raise ValueError('unexpected LLCC child: ' + path)
        if 'compatible' in props:
            for kind in props['compatible'].lower().split(b'\0'):
                if kind in unique and unique[kind] != path:
                    raise ValueError('duplicate LLCC binding: ' + path)
        for key in HANDLES:
            if key not in props:
                continue
            if path in (AOSS, IPCC, GIC) and props[key] != props['phandle']:
                raise ValueError('conflicting LLCC phandle: ' + path)
            target = refs.get(props[key][:4])
            if target and path != target:
                raise ValueError('ambiguous LLCC phandle: ' + path)
    return {'path': LLCC, 'bank_count': 4, 'resource_count': len(BASES),
            'perfmon': PERFMON, 'clock_name': 'qdss_clk', 'clock_provider': AOSS,
            'clock_cells': 0, 'trailing_zero': True, 'mailbox_provider': IPCC,
            'scid': SCID, 'hardware_verified': False}


def check_llcc_rejections(nodes):
    """Apply single mutations only to private copies of the touched property map."""
    check_llcc(nodes)
    qmp, ipcc = nodes[AOSS]['phandle'], nodes[IPCC]['phandle']
    cases = [(p, 'status', b'disabled\0') for p in ('/', '/soc', *BINDINGS)]
    cases += [
        ('/soc', 'ranges', b''), ('/soc', '#size-cells', cells(2)),
        (LLCC, 'reg-names', REG_NAMES.replace(b'llcc0', b'llcc1')),
        (LLCC, 'interrupts', cells(0, 265, 4)), (LLCC, 'interrupt-parent', ipcc),
        (LLCC, 'interrupts-extended', b''), (LLCC + '/extra', 'status', b'okay\0'),
        (PERFMON, 'clocks', qmp), (PERFMON, 'clocks', qmp + cells(1)),
        (PERFMON, 'clocks', ipcc + cells(0)), (PERFMON, 'clocks', qmp + cells(0, 0)),
        (PERFMON, 'clock-names', b'qdss_clk\0qdss_clk\0'), (PERFMON, 'reg', cells(0, 4)),
        (SCID, 'qcom,heuristics-scid', cells(31)), (SCID, 'qcom,freq-threshold-idx', cells(11)),
        (SCID, 'qcom,frequency-threshold-residency', cells(5000, 0)),
        (AOSS, '#clock-cells', cells(1)), (AOSS, 'reg', cells(0xc300000, 0x200)),
        (AOSS, 'mboxes', ipcc + cells(0, 1)), (AOSS, 'interrupt-parent', qmp),
        (IPCC, '#mbox-cells', cells(1)), (IPCC, 'reg', cells(0x443000, 0x1000)),
        (GIC, '#interrupt-cells', cells(2)), (AOSS, 'linux,phandle', ipcc),
    ]
    for i in range(len(BASES)):
        data = bytearray(nodes[LLCC]['reg'])
        data[8 * i + 3] ^= 1
        cases.append((LLCC, 'reg', bytes(data)))
    cases += [('/soc/llcc-duplicate', 'compatible', b'other\0' + kind.upper() + b'\0')
              for path, kind in BINDINGS.items() if path != IPCC]
    cases += [('/soc/llcc-duplicate', key, nodes[path]['phandle'])
              for path in (AOSS, IPCC, GIC) for key in HANDLES]
    for path, key, value in cases:
        trial = {**nodes, path: {**nodes.get(path, {}), key: value}}
        try:
            check_llcc(trial)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid LLCC {path} {key}')
    return len(cases)
