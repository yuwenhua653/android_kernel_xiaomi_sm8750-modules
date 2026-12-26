# SPDX-License-Identifier: GPL-2.0-only
"""Annibale QCE and SPS platform resources. Read flattened trees only."""
import struct

CE = '/soc/qcedev@1de0000'
NS = CE + '/qcom_cedev_ns_cb'
SEC = CE + '/qcom_cedev_s_cb'
SPS = '/soc/qcom,sps'
IRQ = '/soc/interrupt-controller@16000000'
MC = '/soc/interconnect@1'
NOC = '/soc/interconnect@1700000'
SMMU = '/soc/apps-smmu@15000000'
PROVIDERS = {
    IRQ: ('arm,gic-v3', '#interrupt-cells', 3),
    NOC: ('qcom,sun-aggre2_noc', '#interconnect-cells', 1),
    MC: ('qcom,sun-mc_virt', '#interconnect-cells', 1),
    SMMU: ('qcom,qsmmu-v500', '#iommu-cells', 2),
}


def cells(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def check_qce(nodes):
    def expect(path, **fields):
        props = nodes.get(path)
        if props is None or props.get('status', b'okay\0') not in (b'okay\0', b'ok\0'):
            raise ValueError('missing or inactive: ' + path)
        for key, value in fields.items():
            if props.get(key) != value:
                raise ValueError('unexpected property: ' + path + '/' + key)

    handles = {}
    for path, (name, prop, count) in PROVIDERS.items():
        expect(path, compatible=name.encode() + b'\0', **{prop: cells(count)})
        ref = nodes[path].get('phandle', b'')
        if len(ref) != 4 or ref in (cells(0), cells(0xffffffff)) or ref in handles.values():
            raise ValueError('invalid provider handle: ' + path)
        handles[path] = ref
    iommu = handles[SMMU]
    expect('/')
    expect('/soc', **{'interrupt-parent': handles[IRQ], '#address-cells': cells(1),
                       '#size-cells': cells(1)})
    expect(SPS, compatible=b'qcom,msm-sps-4k\0', **{'qcom,pipe-attr-ee': b''})
    expect(CE, compatible=b'qcom,qcedev\0', reg=cells(0x1de0000, 0x20000, 0x1dc4000, 0x28000),
           interrupts=cells(0, 272, 4), interconnects=handles[NOC] + cells(41) + handles[MC] + cells(513),
           iommus=iommu + cells(0x480, 0) + iommu + cells(0x481, 0),
           **{'reg-names': b'crypto-base\0crypto-bam-base\0', 'interrupt-parent': None,
              'interrupts-extended': None, 'interconnect-names': b'data_path\0',
              'qcom,iommu-dma': b'atomic\0', 'qcom,smmu-s1-enable': b'',
              'dma-coherent': b'', 'dma-noncoherent': None, 'qcom,ce-hw-shared': b'',
              'qcom,no-clock-support': b'', 'qcom,no-clk-gating': b'', 'clocks': None})
    expect(NS, compatible=b'qcom,qcedev,context-bank\0', label=b'ns_context\0',
           iommus=iommu + cells(0x481, 0), **{'dma-coherent': b'', 'dma-noncoherent': None,
                                             'qcom,secure-context-bank': None, 'qcom,iommu-vmid': None})
    expect(SEC, compatible=b'qcom,qcedev,context-bank\0', label=b'secure_context\0',
           iommus=iommu + cells(0x483, 0), **{'dma-coherent': None, 'dma-noncoherent': b'',
                                             'qcom,secure-context-bank': b'', 'qcom,iommu-vmid': cells(9)})
    bindings = {b'qcom,qcedev': (CE,), b'qcom,qcedev,context-bank': (NS, SEC),
                b'qcom,msm-sps-4k': (SPS,), b'qcom,msm-sps': ()}
    owners = {v: k for k, v in handles.items()}
    for path, props in nodes.items():
        if path.startswith(CE + '/') and path not in (NS, SEC):
            raise ValueError('extra context node: ' + path)
        for c in props.get('compatible', b'').lower().split(b'\0'):
            if c in bindings and path not in bindings[c]:
                raise ValueError('extra binding: ' + path)
        for key in ('phandle', 'linux,phandle', 'ibm,phandle'):
            if key in props and (owners.get(props[key][:4], path) != path or
                                 handles.get(path, props[key]) != props[key]):
                raise ValueError('ambiguous provider: ' + path)
    return {'path': CE, 'sps': SPS, 'contexts': [NS, SEC], 'providers': sorted(handles)}


def check_qce_rejections(nodes):
    cases = [('/', 'status', b'disabled\0'), ('/soc', 'interrupt-parent', cells(0)),
             (SPS, 'compatible', b'qcom,msm-sps\0'), (SPS, 'qcom,pipe-attr-ee', cells(1)),
             (CE, 'reg', bytes(16)), (CE, 'reg-names', b'crypto-base\0'),
             (CE, 'interrupts', cells(0, 272, 1)), (CE, 'interrupt-parent', cells(0)),
             (CE, 'interconnects', nodes[CE]['interconnects'][:8]),
             (CE, 'iommus', nodes[CE]['iommus'][:12]), (CE, 'dma-noncoherent', b''),
             (CE, 'clocks', cells(0)), (NS, 'label', nodes[SEC]['label']),
             (SEC, 'iommus', nodes[NS]['iommus']), (SEC, 'qcom,iommu-vmid', cells(0)),
             (SEC, 'dma-coherent', b''), (NS, 'qcom,secure-context-bank', b''),
             (NS, 'status', b'disabled\0'), (SMMU, '#iommu-cells', cells(1)),
             (IRQ, 'status', b'disabled\0'), (NOC, 'phandle', nodes[MC]['phandle']),
             (MC, '#interconnect-cells', cells(2)), (CE + '/extra', 'compatible', b'other\0'),
             ('/soc/extra', 'linux,phandle', nodes[SMMU]['phandle']),
             ('/soc/extra', 'compatible', nodes[CE]['compatible'])]
    for path, key, value in cases:
        try:
            check_qce({**nodes, path: {**nodes.get(path, {}), key: value}})
        except ValueError:
            continue
        raise ValueError(f'missed QCE mutation: {path}/{key}')
    return len(cases)
