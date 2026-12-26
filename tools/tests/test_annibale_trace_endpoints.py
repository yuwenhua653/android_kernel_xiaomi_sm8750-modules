# SPDX-License-Identifier: GPL-2.0-only
"""Host-only tests. No hardware, firmware or downloaded DTB is required."""
from copy import deepcopy
from itertools import count
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_trace_endpoints as ep
from annibale_trace_inventory import words


def baseline(offset=0):
    serial = count(offset + 1)
    refs = {p: words(next(serial)) for p in (*ep.trace.PROVIDERS, ep.CSR, ep.SMMU, ep.TRIG, ep.BUFFER,
                                             '/soc/tpdm@10900000')}
    nodes = ep.trace._providers(refs)
    nodes.update({
        ep.SMMU: {'compatible': b'qcom,qsmmu-v500\0', '#iommu-cells': words(2)},
        '/reserved-memory': {},
        ep.BUFFER: {'compatible': b'shared-dma-pool\0', 'reg': words(0, 0x82800000, 0, 0x2000000),
                    'reusable': b''},
        '/soc/pinctrl@f000000': {}, ep.TRIG: {},
        ep.TRIG + '/mux': {'pins': b'gpio73\0', 'function': b'qdss_cti\0'},
        ep.TRIG + '/config': {'pins': b'gpio78\0', 'drive-strength': words(2), 'bias-disable': b''},
    })
    ids = {'funnel': 0xbb908, 'replicator': 0xbb909, 'tpdm': 0xbb968, 'cti': 0xbb922,
           'tpda': 0xbb969, 'tgu': 0xbb999, 'trace_noc': 0xf0c00, 'stm': 0xbb962, 'tmc': 0xbb961}
    for path, props in ep.trace._resources(refs):
        if props['compatible'] == b'arm,primecell\0':
            props[ep.PID] = words(ids[path.split('/')[2].split('@')[0]])
        nodes[path] = {**props, 'coresight-name': path.encode() + b'\0'}
    for unit, kind, props in ep._bindings(refs):
        if kind in ep.AMBA:
            props[ep.PID] = words(ids[kind])
        else:
            props['compatible'] = ep.INTERNAL[kind][int(unit == 'dummy-eud')].encode() + b'\0'
        nodes['/soc/' + unit] = {**props, 'coresight-name': unit.encode() + b'\0'}
    nodes['/soc/tmc@1004f000']['coresight-name'] = b'coresight-tmc-etr1\0'
    for unit, comp in ep.EXTERNAL.items():
        nodes['/soc/' + unit] = {'compatible': comp.encode() + b'\0', 'coresight-name': unit.encode() + b'\0'}
    for path, ref in refs.items():
        nodes[path]['phandle'] = ref
    links = ep._links()
    addrs = {key: words(next(serial)) for key in links}
    for key, target in links.items():
        unit, direction, index = key
        group = f'/soc/{unit}/{direction}-ports'
        nodes.setdefault(group, {})
        numbered = index or (unit, direction, 1) in links
        port = group + ('/port@%x' % index if numbered else '/port')
        nodes[port] = {'reg': words(index)} if numbered else {}
        props = {'phandle': addrs[key], 'remote-endpoint': addrs[target]}
        if key == ('funnel@10902000', 'out', 0):
            props['source'] = refs['/soc/tpdm@10900000']
        nodes[port + '/endpoint'] = props
    return nodes


class TestTraceEndpoints(unittest.TestCase):
    def test_inventory_renumbering_and_fault_injection(self):
        nodes = baseline()
        original = deepcopy(nodes)
        result = ep.check_endpoints(nodes)
        self.assertEqual(result, ep.check_endpoints(baseline(800)))
        self.assertFalse(result['hardware_verified'])
        self.assertEqual(len(result['drivers']), 11)
        for kind, on, off in [
                ('cti', 19, 15), ('stm', 1, 0), ('tmc', 7, 0), ('tpda', 10, 1), ('trace_noc', 4, 1),
                ('tgu', 3, 0), ('dummy', 7, 1), ('qmi', 4, 0), ('remote_etm', 4, 0),
                ('tmc_sec', 1, 0), ('uetm', 10, 0)]:
            mode = 'primecell' if kind in ep.AMBA else 'internal_of'
            self.assertEqual(result['drivers']['coresight_' + kind], {mode: on, 'disabled': off})
        self.assertEqual(result['cti_mux_config_differences'], 1)
        self.assertEqual(result['graph'], {
            'outputs': 181, 'enabled_outputs': 153, 'external_inputs': 10,
            'one_way_references': 2, 'two_node_loops': 1, 'disabled_source_selectors': 1,
            'target_counts': {'coresight_dummy': 1, 'coresight_tmc': 7, 'coresight_tmc_sec': 1,
                              'coresight_tpda': 32, 'coresight_trace_noc': 28, 'coresight_qmi': 9},
        })
        self.assertEqual(ep.check_endpoint_rejections(nodes), 44)
        self.assertEqual(nodes, original)

    def test_masked_matches_and_missing_properties(self):
        nodes = baseline()
        for name, pid in [('tgu@10b0e000', 0x3b999), ('tn@109ab000', 0xf0cff),
                          ('cti@10010000', 0x1bb922), ('tpda@10c38000', 0xfb969)]:
            nodes['/soc/' + name][ep.PID] = words(pid)
        self.assertEqual(ep.check_endpoints(nodes), ep.check_endpoints(baseline()))
        for name, item in [('cti@10010000', ep.PID), ('tmc-modem', 'qcom,secure-component'),
                           ('tmc@1004f000', 'iommus'), ('audio-qmi', 'qcom,inst-id'),
                           ('tpdm@10900000', 'phandle'), ('dummy-eud', 'compatible')]:
            trial = baseline()
            del trial['/soc/' + name][item]
            with self.subTest(name=name, item=item), self.assertRaises(ValueError):
                ep.check_endpoints(trial)

    def test_swapped_reciprocal_edges_and_wrong_supplier(self):
        nodes = baseline()
        outs = [nodes[f'/soc/etr1-replicator/out-ports/port@{i}/endpoint'] for i in range(2)]
        ins = [nodes[f'/soc/{sink}/in-ports/port/endpoint'] for sink in ('tmc-modem', 'tmc@1004f000')]
        for group in (ins, outs):
            a, b = group
            a['remote-endpoint'], b['remote-endpoint'] = b['remote-endpoint'], a['remote-endpoint']
        with self.assertRaises(ValueError):
            ep.check_endpoints(nodes)
        for path, key, value in [
                ('/soc/cti@10010000', 'compatible', b'arm,coresight-cti\0'),
                ('/soc/tmc@10048000', 'coresight-csr', nodes[ep.SMMU]['phandle']),
                ('/soc/turing-etm0', 'qcom,secure-component', b''),
                ('/soc/uc_uetm0', 'core', words(0)),
                ('/soc/dummy-eud', 'compatible', b'arm,coresight-dummy-sink\0qcom,coresight-qmi\0')]:
            trial = baseline()
            trial[path][key] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                ep.check_endpoints(trial)

    def test_raw_elf_aliases(self):
        self.assertEqual(set(ep.ALIASES), set(ep.ENDPOINT_MODULES) | {'stm_core', 'usb_f_qdss'})
        for name, values in ep.ALIASES.items():
            ep.check_endpoint_aliases(name.replace('_', '-') + '.ko', list(reversed(values)))
            for invalid in [values + ('of:N*T*Carm,primecell',)] + ([values[:-1], values * 2] if values else []):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    ep.check_endpoint_aliases(name, invalid)
        ep.check_endpoint_aliases('coresight_tgu', [])
        ep.check_endpoint_aliases('coresight_tpda', ['amba:d???[37BF]B969'])
        ep.check_endpoint_aliases('coresight_trace_noc', ['amba:d???F0C??'])
        ep.check_endpoint_aliases('usb_f_qdss', ['usbfunc:qdss'])
        with self.assertRaises(ValueError):
            ep.check_endpoint_aliases('other', [])

    def test_source_table_or_export_drift(self):
        def example(path):
            if path.name == 'coresight-priv.h':
                return ('#define CS_AMBA_ID(pid) .mask = 0x000fffff\n'
                        '#define CS_AMBA_ID_DATA(pid,d) .mask = 0x000fffff\n'
                        '#define CS_AMBA_UCI_ID(pid,u) __CS_AMBA_UCI_ID(pid, 0x000fffff,u)\n')
            kind = path.stem.removeprefix('coresight-').removesuffix('-core').replace('-', '_')
            if kind in ep.INTERNAL:
                rows = ''.join('.compatible = "' + c + '",' for c in ep.INTERNAL[kind])
                return 'matches[] = {\n' + rows + '\n};\n.of_match_table = matches'
            mask, ids = ep.AMBA[kind]
            rows = ''.join(f'CS_AMBA_ID({pid:#x}),' if mask == 0xfffff else
                           f'{{.id = {pid:#x}, .mask = {mask:#x}}},' for pid in ids)
            export = '' if kind == 'tgu' else 'MODULE_DEVICE_TABLE(amba, matches);'
            return 'matches[] = {\n' + rows + '\n};\n.id_table = matches;\n' + export

        with patch.object(Path, 'read_text', example):
            ep.check_endpoint_driver_ids('.')
        for token in ('0x000fffff', '0x3b999', '0x3ffff', '0xfff00', '0xbb9a8', 'secure-etr', 'MODULE_DEVICE_TABLE'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                with patch.object(Path, 'read_text', lambda p: example(p).replace(token, '0x1234')):
                    ep.check_endpoint_driver_ids('.')


if __name__ == '__main__':
    unittest.main()
