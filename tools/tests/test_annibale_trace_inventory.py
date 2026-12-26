# SPDX-License-Identifier: GPL-2.0-only
"""Host-only CoreSight driver-table and Annibale resource checks."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_trace_inventory as trace


def baseline(offset=0):
    refs = {p: trace.words(i + 1 + offset) for i, p in enumerate(trace.PROVIDERS)}
    nodes = trace._providers(refs)
    for p, ref in refs.items():
        nodes[p]['phandle'] = ref
    ids = {'funnel': 0xbb908, 'replicator': 0xbb909, 'tpdm': 0xbb968}
    for path, props in trace._resources(refs):
        props['coresight-name'] = path.encode() + b'\0'
        if props['compatible'] == b'arm,primecell\0':
            props[trace.PID] = trace.words(ids[path.split('/')[2].split('@')[0]])
        nodes[path] = props
    return nodes


class TestTraceInventory(unittest.TestCase):
    def test_masked_amba_and_static_are_distinct(self):
        for kind, pid in [('funnel', 0xbb908), ('funnel', 0x1bb9eb),
                          ('replicator', 0xbb909), ('replicator', 0x2bb9ec),
                          ('tpdm', 0xbb968), ('tpdm', 0x3b968)]:
            with self.subTest(kind=kind, pid=pid):
                props = {'compatible': b'arm,primecell\0', trace.PID: trace.words(pid)}
                self.assertEqual(trace.match_trace(props), (kind, 'primecell'))
                self.assertIsNone(trace.match_trace({trace.PID: trace.words(pid)}))
        self.assertEqual(trace.match_trace({'compatible': b'arm,coresight-replicator\0'}),
                         ('replicator', 'static'))
        self.assertIsNone(trace.match_trace({'compatible': b'arm,primecell\0',
                                             trace.PID: trace.words(0xbb900)}))
        for pid in (b'', trace.words(0xbb908, 0xbb909)):
            with self.assertRaises(ValueError):
                trace.match_trace({'compatible': b'arm,primecell\0', trace.PID: pid})

    def test_counts_and_immutable_rejections(self):
        nodes = baseline()
        before = deepcopy(nodes)
        result = trace.check_trace(nodes)
        self.assertEqual(result, trace.check_trace(baseline(250)))
        for kind, sizes in [('funnel', (10, 20, 0)), ('replicator', (1, 13, 0)), ('tpdm', (4, 41, 24))]:
            row = result['drivers']['coresight_' + kind]
            self.assertEqual((row['static'], row['primecell'], row['disabled_primecell']), sizes)
        self.assertEqual([result[k] for k in ('csr_nodes', 'atclk_nodes', 'power_domain_nodes',
                                              'duplicate_funnels', 'active_scm_checks')],
                         [2, 27, 14, 2, 2])
        self.assertFalse(result['hardware_verified'])
        self.assertEqual(trace.check_trace_rejections(nodes), 46)
        self.assertEqual(nodes, before)

    def test_swapped_states_and_wrong_provider(self):
        n = baseline()
        active, disabled = '/soc/tpdm@10cc1000', '/soc/tpdm@10cc0000'
        n[active]['status'] = n[disabled].pop('status')
        with self.assertRaises(ValueError):
            trace.check_trace(n)
        for path, key, value in [
                (trace.PD[0], 'power-domains', trace.words(0)),
                (trace.IPCC, 'phandle', trace.words(0xffffffff)),
                (trace.CPUCP, '#mbox-cells', trace.words(2)),
                (trace.ATCLK, 'reg', trace.words(0x80)),
                ('/soc/tpdm@1084f00', 'reg', trace.words(0x1084f00, 0x1000)),
                ('/soc/funnel@1080d000', 'reg', trace.words(0x1080d000, 0x1000, 0x10987000, 0x1000)),
                ('/soc/replicator@134a0000', 'compatible', b'arm,primecell\0unreviewed\0'),
                ('/soc/etr1-replicator', 'coresight-name', b'/soc/funnel-etm0\0')]:
            n = baseline()
            n[path][key] = value
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                trace.check_trace(n)

    def test_remove_gate_or_inject_duplicate(self):
        n = baseline()
        del n['/soc/tpdm@10003000']['qcom,hw-enable-check']
        with self.assertRaises(ValueError):
            trace.check_trace(n)
        n = baseline()
        n['/soc/unknown'] = dict(n['/soc/replicator@134a0000'])
        with self.assertRaises(ValueError):
            trace.check_trace(n)
        n = baseline()
        del n['/soc/tpdm@10981000']
        with self.assertRaises(ValueError):
            trace.check_trace(n)

    def test_source_mask_drift(self):
        def source(dummy, *args, **kwargs):
            if dummy.name == 'coresight-priv.h':
                return '#define CS_AMBA_ID(pid) { .id = pid, .mask = 0x000fffff, }'
            kind = dummy.stem.split('-')[-1]
            field = 'tpdm_ids' if kind == 'tpdm' else 'dynamic_' + kind + '_ids'
            rows = {'tpdm': '{.id = 0x0003b968, .mask = 0x0003ffff},',
                    'funnel': '{.id=0xbb908,.mask=0xfffff}, {.id=0xbb9eb,.mask=0xfffff},',
                    'replicator': 'CS_AMBA_ID(0xbb909), CS_AMBA_ID(0xbb9ec),'}[kind]
            aliases = ', '.join('.compatible = "' + k.decode() + '"' for k, v in trace.STATIC.items()
                                if kind == v)
            return (field + '[] = {\n' + rows + '\n};\n.id_table = ' + field +
                    ',\nstatic_' + kind + '_match[] = {\n' + aliases + '\n};')

        with patch.object(Path, 'read_text', source):
            trace.check_trace_driver_ids('.')
        for field in ('0x000fffff', '0x0003ffff', '0xbb9eb', '0xbb9ec', 'static-tpdm'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                with patch.object(Path, 'read_text', lambda p: source(p).replace(field, '0x1234')):
                    trace.check_trace_driver_ids('.')
