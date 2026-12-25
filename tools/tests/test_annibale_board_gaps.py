# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_annibale_board_gaps import evidence, index_tree, literal_aliases, required_closure


class TestBoardGaps(unittest.TestCase):
    def test_reject_swapped_amplifier_directories(self):
        from unittest.mock import patch
        from audit_annibale_board_gaps import inspect

        with patch('audit_annibale_board_gaps.audit', return_value={'audio_variant': 'sia'}):
            with self.assertRaisesRegex(ValueError, 'audio family mismatch: common-tfa'):
                inspect(Path('.'), Path('.'), {}, {'modules': {}}, Path('modules.builtin'))

    def test_unexported_match_tables_are_distinct(self):
        keys = literal_aliases(['platform:abc', 'of:N*T*Cfoo,abcC*', 'of:N*T*Cfoo,abc',
                                'of:N*T*Cfoo,ab*', 'rpmsg:foo,abc'])
        self.assertEqual(keys, {'foo,abc'})
        self.assertEqual(evidence(set(), {'sun': {}})['binding'], 'no_literal_of_alias')
        self.assertEqual(evidence(keys, {'sun': {}})['binding'], 'no_active_match')

    def test_parent_filter_and_count_once_per_tree(self):
        nodes = {'/disabled/child': {'compatible': b'foo,abc\0'},
                 '/live': {'compatible': b'foo,abc\0foo,def\0'},
                 '/live2': {'compatible': b'foo,abc\0'}}
        idx = index_tree(nodes, lambda _, p: not p.startswith('/disabled'))
        r = evidence({'foo,abc', 'foo,def'}, {'sun': idx, 'sunp': {}})
        self.assertEqual(r['active_paths'], {'/live': ['sun'], '/live2': ['sun']})
        self.assertEqual((r['binding'], r['matched_trees']), ('active_subset', 1))
        self.assertEqual(evidence({'foo,abc'}, {'sun': idx})['binding'], 'active_all')

    def test_shared_and_missing_providers(self):
        d = {n: {'depends': deps} for n, deps in {'a': ['b', 'c'], 'b': ['d'],
             'c': ['d'], 'd': []}.items()}
        self.assertEqual(required_closure('a', d, {'c', 'd'}), ['b'])
        self.assertEqual(required_closure('a', d, set()), ['b', 'c', 'd'])
        d['d']['depends'] = ['a']
        with self.assertRaises(ValueError):
            required_closure('a', d, set())
        del d['d']
        with self.assertRaises(ValueError):
            required_closure('a', d, set())


class TestAuxiliaryTrials(unittest.TestCase):
    def test_separate_trials(self):
        from qualify_annibale_isolated import check_extension, trial_policy

        base = {'roots': ['base'], 'ownership': [], 'board_requires': {}}
        for group, name in [('adsp', 'adsp_sleepmon'), ('dmof', 'qti_dmof_scmi'),
                            ('t1', 'gpio_mi_t1')]:
            with self.subTest(group=group):
                trial = trial_policy(base, group)
                self.assertEqual(trial['roots'], ['base', name])
                self.assertEqual(base['roots'], ['base'])
                self.assertEqual(trial['ownership'][0]['partition'], 'vendor_dlkm')
                self.assertTrue(trial['board_requires'][name]['modules'])
                with self.assertRaises(ValueError):
                    trial_policy(trial, group)
                current = {'partitions': {'vendor_dlkm': ['base']}}
                extension = {'partitions': {'vendor_dlkm': ['base', name]}, 'ordering_edges': []}
                check_extension(current, extension, group)
                extension['ordering_edges'].append({'before': name, 'after': 'base'})
                with self.assertRaises(ValueError):
                    check_extension(current, extension, group)

    def test_reject_mixed_t1_or_wrong_remote(self):
        from qualify_annibale_isolated import auxiliary, cells, TLMM, PINS, ADSP, SCMI, VENDOR

        paths = {'gpio_mi_t1': '/modem', 'adsp_sleepmon': '/monitor'}
        handles = {TLMM: cells(1), PINS: cells(2), ADSP: cells(3)}
        pins = b'gpio46\0gpio146\0gpio147\0'
        nodes = {TLMM: {'compatible': b'qcom,sun-tlmm\0', '#gpio-cells': cells(2)},
                 PINS: {}, PINS + '/mux': {'function': b'gpio\0', 'pins': pins},
                 PINS + '/config': {'pins': pins, 'drive-strength': cells(2),
                                    'bias-disable': b'', 'output-enable': b''},
                 '/modem': {'first-gpio': cells(46), 'gpio-count': cells(3),
                            'pinctrl-0': handles[PINS], 'mi-t1-gpio-1': cells(1, 46, 0),
                            'mi-t1-gpio-2': cells(1, 146, 0), 'mi-t1-gpio-3': cells(1, 147, 0)},
                 '/monitor': {'qcom,rproc-handle': handles[ADSP]},
                 ADSP: {'compatible': b'qcom,sun-adsp-pas\0'},
                 SCMI: {'compatible': b'arm,scmi\0'},
                 VENDOR: {'reg': cells(0x80), '#clock-cells': cells(1)}}

        def validate(data):
            auxiliary(data, paths, lambda tree, path: path in tree, handles.__getitem__)

        validate(nodes)
        for path, key, bad in [('/modem', 'gpio-count', cells(4)), ('/modem', 'clocks', bytes(4)),
                               ('/modem', 'mi-t1-gpio-3', cells(1, 146, 0)),
                               ('/modem', 'mi-t1-gpio-4', cells(1, 147, 1)),
                               (PINS + '/config', 'output-low', b''),
                               ('/monitor', 'qcom,rproc-handle', handles[TLMM]),
                               (VENDOR, 'reg', cells(0x14))]:
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                validate({**nodes, path: {**nodes[path], key: bad}})
