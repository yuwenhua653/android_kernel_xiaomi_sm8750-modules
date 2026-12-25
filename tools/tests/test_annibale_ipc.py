# SPDX-License-Identifier: GPL-2.0-only
"""Annibale IPC order and device-tree contract tests, using synthetic handles."""
import copy
import struct
import unittest
from types import SimpleNamespace

from annibale_ipc import (BRIDGE, CHANNELS, GLINK, GLINK_PKT, IPCC, IPC_MODULES,
                          IPC_PROVIDERS, MODEM_DS, REMOTE, RX, SLEEP, SMP, SPSS, TX,
                          check_ipc_order, check_ipc_rejections, inspect_ipc)


def cells(blob):
    return [value for (value,) in struct.iter_unpack('>I', blob)]


def sample():
    nodes = {'/': {}, '/soc': {}}

    def node(path, **props):
        def pack(value):
            if isinstance(value, str):
                return value.encode() + b'\0'
            return b''.join(struct.pack('>I', v) for v in value)
        nodes[path] = {key: pack(val) for key, val in props.items()}

    node(IPCC, compatible='qcom,ipcc', phandle=[971], reg=[0x406000, 4096],
         interrupts=[0, 229, 4], **{'interrupt-controller': [], '#interrupt-cells': [3],
                                     '#mbox-cells': [2]})
    for root, (compat, label, pid, client) in REMOTE.items():
        node(root, compatible=f'qcom,sun-{compat}-pas')
        node(root + '/glink-edge', label=label, mboxes=[971, client, 0],
             interrupts=[client, 0, 1], **{'interrupt-parent': [971], 'qcom,remote-pid': [pid]})
    node(MODEM_DS, **{'qcom,glink-channels': 'DS'})
    node(SMP, compatible='qcom,smp2p', mboxes=[971, 3, 2], interrupts=[3, 2, 1],
         **{'qcom,smem': [443, 429], 'qcom,local-pid': [0], 'qcom,remote-pid': [2],
            'interrupt-parent': [971]})
    node(TX, phandle=[357], **{'#qcom,smem-state-cells': [1], 'qcom,entry-name': 'sleepstate'})
    node(RX, phandle=[644], **{'interrupt-controller': [], '#interrupt-cells': [2],
                               'qcom,entry-name': 'sleepstate_see'})
    node(SLEEP, compatible='qcom,smp2p-sleepstate', interrupts=[0, 0],
         **{'qcom,smem-states': [357, 0], 'interrupt-parent': [644],
            'interrupt-names': 'smp2p-sleepstate-in'})
    node(BRIDGE, compatible='qcom,qsee-ipc-irq-bridge')
    node(SPSS, label='spss', interrupts=[16, 1, 1],
         **{'interrupt-parent': [971], 'qcom,dev-name': 'qsee_ipc_irq_spss'})
    node(GLINK, compatible='qcom,glinkpkt')
    for suffix, edge, name, dev, close in CHANNELS:
        props = {'qcom,glinkpkt-edge': edge, 'qcom,glinkpkt-ch-name': name,
                 'qcom,glinkpkt-dev-name': dev}
        if close:
            props['qcom,glinkpkt-enable-ch-close'] = []
        node(GLINK + '/qcom,glinkpkt-' + suffix, **props)
    return SimpleNamespace(nodes=nodes)


class IPCContracts(unittest.TestCase):
    def test_resources_and_mutations(self):
        tree = sample()
        before = copy.deepcopy(tree.nodes)
        result = inspect_ipc(tree, cells)
        self.assertEqual(result['glink_pkt']['ports'], 17)
        self.assertEqual(result['glink_pkt']['close_on_last_fd'],
                         ['qmc_dma', 'qmc_cma', 'ims_dc_sub1', 'ims_dc_sub2'])
        self.assertEqual(check_ipc_rejections(tree, cells), 24)
        self.assertEqual(before, tree.nodes)

    def test_reject_duplicate_handles_or_endpoint_and_disabled_parent(self):
        for name, props in (('/soc/extra', {'phandle': struct.pack('>I', 971)}),
                            ('/soc/duplicate', {'compatible': b'qcom,smp2p-sleepstate\0'}),
                            ('/soc', {'status': b'disabled\0'})):
            tree = sample()
            tree.nodes[name] = props
            with self.assertRaises(ValueError):
                inspect_ipc(tree, cells)

    def test_required_packet_order(self):
        providers = list(dict.fromkeys(n for seq in IPC_PROVIDERS.values() for n in seq))
        valid = providers + list(IPC_MODULES)
        self.assertEqual(check_ipc_order([n.replace('_', '-') + '.ko' for n in valid]), 11)
        for sequence in [valid + [GLINK_PKT], valid + [IPC_MODULES[0]], valid + ['smp2p'],
                         [n for n in valid if n != 'rproc_qcom_common'],
                         [n for n in valid if n != 'qcom_ipcc'] + ['qcom_ipcc']]:
            with self.assertRaises(ValueError):
                check_ipc_order(sequence)
        for name in (GLINK_PKT, *IPC_PROVIDERS[GLINK_PKT]):
            with self.assertRaises(ValueError):
                check_ipc_order([n for n in valid if n != name])
        with self.assertRaises(ValueError):
            check_ipc_order([GLINK_PKT] + providers + list(IPC_MODULES[:-1]))


if __name__ == '__main__':
    unittest.main()
