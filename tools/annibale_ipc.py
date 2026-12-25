# SPDX-License-Identifier: GPL-2.0-only
"""Annibale IPC checks for a fully composed tree and an ordered OSS load plan."""
from pathlib import Path
from types import SimpleNamespace

IPC_MODULES = ('smp2p_sleepstate', 'qsee_ipc_irq_bridge')
GLINK_PKT = 'glink_pkt'
IPC_PROVIDERS = {
    'smp2p_sleepstate': ('smem', 'qcom_ipcc', 'smp2p'),
    'qsee_ipc_irq_bridge': ('qcom_ipcc', 'qcom_ipc_logging', 'rproc_qcom_common', 'qcom_spss'),
    'glink_pkt': ('qcom_ipc_logging', 'qcom_glink', 'qcom_glink_smem', 'qcom_q6v5_pas'),
}
IPCC = '/soc/qcom,ipcc@406000'
SMP = '/soc/qcom,smp2p-adsp'
TX = SMP + '/sleepstate-out'
RX = SMP + '/qcom,sleepstate-in'
SLEEP = '/soc/qcom,smp2p_sleepstate'
BRIDGE = '/soc/qcom,qsee_ipc_irq_bridge'
SPSS = BRIDGE + '/qcom,qsee-ipc-irq-spss'
GLINK = '/soc/qcom,glinkpkt'
REMOTE = {
    # compatible suffix, GLINK label, remote PID, IPCC client
    '/soc/remoteproc-spss@1880000': ('spss', 'spss', 8, 16),
    '/soc/remoteproc-adsp@03000000': ('adsp', 'adsp', 2, 3),
    '/soc/remoteproc-mss@04080000': ('modem', 'modem', 1, 2),
    '/soc/remoteproc-cdsp@32300000': ('cdsp', 'cdsp', 5, 6),
}
MODEM_DS = '/soc/remoteproc-mss@04080000/glink-edge/qcom,modem_ds'
# DT suffix, transport edge, RPMSG name, character device name, close on last FD
CHANNELS = (
    ('at-mdm0', 'mpss', 'DS', 'at_mdm0', False),
    *((f'{kind}-{edge}', edge, f'LOOPBACK_{channel}_{edge.upper()}',
       f'glink_pkt_{kind}_{edge}', False)
      for edge in ('cdsp', 'lpass', 'mpss') for kind, channel in (('ctrl', 'CTL'), ('data', 'DATA'))),
    ('apr-apps2', 'adsp', 'apr_apps2', 'apr_apps2', False),
    ('data40-cntl', 'mpss', 'DATA40_CNTL', 'smdcntl8', False),
    ('data1', 'mpss', 'DATA1', 'smd7', False),
    ('data4', 'mpss', 'DATA4', 'smd8', False),
    ('data11', 'mpss', 'DATA11', 'smd11', False),
    ('qmc-dma', 'mpss', 'QMC_DMA_LINE', 'qmc_dma', True),
    ('qmc-cma', 'mpss', 'QMC_CMA_LINE', 'qmc_cma', True),
    ('ims-sub-1', 'mpss', 'Ims_dc_sub1', 'ims_dc_sub1', True),
    ('ims-sub-2', 'mpss', 'Ims_dc_sub2', 'ims_dc_sub2', True),
    ('xpan_control', 'adsp', 'bt_cp_ctrl', 'bt_cp_ctrl', False),
)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def check_ipc_order(seq, include_glink=False):
    """The normal plan must not silently acquire the experimental packet driver."""
    order = [Path(s).stem.replace('-', '_') for s in seq]
    wanted = IPC_MODULES + ((GLINK_PKT,) if include_glink else ())
    if not include_glink:
        _require(GLINK_PKT not in order, 'glink_pkt is restricted to disposable trials')
    checks = 0
    for module in wanted:
        _require(order.count(module) == 1, f'{module}: expected exactly one entry')
        for provider in IPC_PROVIDERS[module]:
            _require(order.count(provider) == 1 and order.index(provider) < order.index(module),
                     f'{module}: missing, repeated or late provider {provider}')
            checks += 1
    return checks


def inspect_ipc(tree, cells):
    """Validate provider identities and complete resource tuples, never phandle numbers."""
    nodes = tree.nodes

    def active(path):
        while True:
            if path not in nodes or nodes[path].get('status', b'okay\0') not in (b'ok\0', b'okay\0'):
                return False
            if path == '/':
                return True
            path = path.rsplit('/', 1)[0] or '/'

    def prop(path, key, expected):
        _require(active(path), f'{path}: absent or disabled')
        actual = nodes[path].get(key)
        if isinstance(expected, str):
            expected = expected.encode() + b'\0'
        elif isinstance(expected, list):
            _require(actual is not None and len(actual) == 4 * len(expected), f'{path}: bad {key} size')
            actual = list(cells(actual))
        _require(actual == expected, f'{path}: wrong {key}')

    def handle(path):
        raw = nodes.get(path, {}).get('phandle', b'')
        _require(len(raw) == 4 and cells(raw)[0] not in (0, 0xffffffff),
                 f'{path}: missing or reserved phandle')
        _require(sum(n.get('phandle') == raw for n in nodes.values()) == 1,
                 f'{path}: duplicate provider handle')
        return cells(raw)[0]

    def irq(path, parent, spec):
        prop(path, 'interrupt-parent', [parent])
        prop(path, 'interrupts', spec)
        _require('interrupts-extended' not in nodes[path], f'{path}: IRQ override')

    def children(path):
        return {p for p in nodes if p.rsplit('/', 1)[0] == path and active(p)}

    for path, compatible in ((SLEEP, 'qcom,smp2p-sleepstate'),
                             (BRIDGE, 'qcom,qsee-ipc-irq-bridge'), (GLINK, 'qcom,glinkpkt')):
        bound = {p for p, n in nodes.items()
                 if compatible.encode() in n.get('compatible', b'').split(b'\0') and active(p)}
        _require(bound == {path}, f'{path}: missing or duplicate endpoint')

    prop(IPCC, 'compatible', 'qcom,ipcc')
    prop(IPCC, 'reg', [0x406000, 0x1000])
    prop(IPCC, 'interrupt-controller', b'')
    prop(IPCC, '#interrupt-cells', [3])
    prop(IPCC, '#mbox-cells', [2])
    prop(IPCC, 'interrupts', [0, 229, 4])
    _require('interrupts-extended' not in nodes[IPCC], 'IPCC IRQ override')
    ipcc = handle(IPCC)
    for path, (compat, label, pid, client) in REMOTE.items():
        prop(path, 'compatible', f'qcom,sun-{compat}-pas')
        edge = path + '/glink-edge'
        prop(edge, 'label', label)
        prop(edge, 'qcom,remote-pid', [pid])
        prop(edge, 'mboxes', [ipcc, client, 0])
        irq(edge, ipcc, [client, 0, 1])

    prop(SMP, 'compatible', 'qcom,smp2p')
    prop(SMP, 'qcom,smem', [443, 429])
    prop(SMP, 'qcom,local-pid', [0])
    prop(SMP, 'qcom,remote-pid', [2])
    prop(SMP, 'mboxes', [ipcc, 3, 2])
    irq(SMP, ipcc, [3, 2, 1])
    prop(TX, 'qcom,entry-name', 'sleepstate')
    prop(TX, '#qcom,smem-state-cells', [1])
    prop(RX, 'qcom,entry-name', 'sleepstate_see')
    prop(RX, 'interrupt-controller', b'')
    prop(RX, '#interrupt-cells', [2])
    # DT selector zero and the peer's awake bit 12 are different quantities.
    prop(SLEEP, 'qcom,smem-states', [handle(TX), 0])
    prop(SLEEP, 'interrupt-names', 'smp2p-sleepstate-in')
    irq(SLEEP, handle(RX), [0, 0])

    _require(children(BRIDGE) == {SPSS}, 'QSEE: expected a single SPSS port')
    prop(SPSS, 'label', 'spss')
    prop(SPSS, 'qcom,dev-name', 'qsee_ipc_irq_spss')
    irq(SPSS, ipcc, [16, 1, 1])

    prop(MODEM_DS, 'qcom,glink-channels', 'DS')
    prefix = GLINK + '/qcom,glinkpkt-'
    _require(children(GLINK) == {prefix + ch[0] for ch in CHANNELS}, 'GLINK packet ports changed')
    for suffix, edge, channel, name, close in CHANNELS:
        path = prefix + suffix
        prop(path, 'qcom,glinkpkt-edge', edge)
        prop(path, 'qcom,glinkpkt-ch-name', channel)
        prop(path, 'qcom,glinkpkt-dev-name', name)
        prop(path, 'qcom,glinkpkt-enable-ch-close', b'' if close else None)
        prop(path, 'qcom,glinkpkt-fragmented-read', None)

    return {
        'smp2p_sleepstate': {'path': SLEEP, 'provider': SMP, 'smem': [443, 429],
                            'state_selector': 0, 'irq': [0, 0]},
        'qsee_ipc_irq_bridge': {'path': BRIDGE, 'port': 'qsee_ipc_irq_spss',
                               'provider': IPCC, 'irq': [16, 1, 1], 'ssr': 'spss'},
        'glink_pkt': {'path': GLINK, 'ports': len(CHANNELS),
                      'close_on_last_fd': [row[3] for row in CHANNELS if row[-1]],
                      'experimental': True},
    }


def check_ipc_rejections(tree, cells):
    """Run against a known-good merge. Do not change the input or its nested mappings."""
    inspect_ipc(tree, cells)
    nodes = tree.nodes
    port = GLINK + '/qcom,glinkpkt-'
    cases = (
        (IPCC, 'status', b'disabled\0'),
        (IPCC, '#interrupt-cells', bytes(4)),
        (SMP, 'mboxes', nodes[SMP]['mboxes'][:-4]),
        (SMP, 'qcom,smem', bytes(8)),
        (SMP, 'qcom,remote-pid', bytes(4)),
        (TX, '#qcom,smem-state-cells', bytes(4)),
        (RX, 'qcom,entry-name', b'sleepstate\0'),
        (SLEEP, 'qcom,smem-states', nodes[TX]['phandle'] + bytes.fromhex('0000000c')),
        (SLEEP, 'interrupt-parent', nodes[TX]['phandle']),
        (SLEEP, 'interrupt-names', b'sleepstate\0'),
        (SPSS, 'interrupt-parent', nodes[RX]['phandle']),
        (SPSS, 'interrupts', bytes.fromhex('00000010 00000000 00000001')),
        (SPSS, 'interrupts-extended', bytes(16)),
        (SPSS, 'label', b'adsp\0'),
        (SPSS, 'qcom,dev-name', b'qsee_ipc_irq\0'),
        ('/soc/remoteproc-spss@1880000/glink-edge', 'qcom,remote-pid', bytes(4)),
        (MODEM_DS, 'qcom,glink-channels', b'DATA1\0'),
        (port + 'at-mdm0', 'status', b'disabled\0'),
        (port + 'ims-sub-1', 'qcom,glinkpkt-ch-name', b'Ims_dc_sub2\0'),
        (port + 'ims-sub-2', 'qcom,glinkpkt-enable-ch-close', bytes(4)),
        (port + 'xpan_control', 'qcom,glinkpkt-edge', b'cdsp\0'),
        (port + 'qmc-cma', 'qcom,glinkpkt-dev-name', b'qmc_dma\0'),
        (port + 'data4', 'qcom,glinkpkt-fragmented-read', b''),
        (BRIDGE + '/extra', 'label', b'spss\0'),
    )
    for path, key, value in cases:
        trial = dict(nodes)
        trial[path] = {**nodes.get(path, {}), key: value}
        try:
            inspect_ipc(SimpleNamespace(nodes=trial), cells)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid {path} {key}')
    return len(cases)
