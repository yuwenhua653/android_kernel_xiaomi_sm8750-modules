# SPDX-License-Identifier: GPL-2.0-only
"""Exercise mixed-width clock specifiers on Sun and Sun v2."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_media_clocks as clk
from annibale_media_clocks import cells, strings


def active(nodes, path):
    while nodes[path].get('status', b'okay\0') in (b'okay\0', b'ok\0'):
        if path == '/':
            return True
        path = path.rpartition('/')[0] or '/'
    return False


def fixture(version, offset=0):
    v = version << 16
    nodes = {'/': {'qcom,msm-id': cells(618, v, 639, v, 16777834, v, 16777855, v),
                   'qcom,board-id': cells(262152, 0), 'xiaomi,miboard-id': cells(11, 0)},
             '/soc': {'#address-cells': cells(1), '#size-cells': cells(1)}}

    def put(path, **props):
        nodes[path] = props
        while path != '/':
            path = path.rpartition('/')[0] or '/'
            nodes.setdefault(path, {})

    # Some selectors intentionally equal valid phandles, as in the real DT.
    def h(value):
        return cells(offset + value)

    put(clk.RSC, compatible=strings('qcom,rpmh-rsc'))
    put(clk.DRV, **{'qcom,drv-id': cells(2)})
    put(clk.RPMH, compatible=strings('qcom,sun-rpmh-clk'), phandle=h(1), **{'#clock-cells': cells(1)})
    put(clk.GCC, compatible=strings('qcom,sun-gcc', 'syscon'), phandle=h(5),
        reg=cells(0x100000, 0x1f4200), **{'#clock-cells': cells(1)})
    put(clk.SLEEP, compatible=strings('fixed-clock'), phandle=h(6),
        **{'clock-frequency': cells(32000), '#clock-cells': cells(0),
           'clock-output-names': strings('sleep_clk')})
    put(clk.CRMC, compatible=strings('syscon'), phandle=h(17), reg=cells(0xadcd600, 0x2000))
    put(clk.CRM, compatible=strings('qcom,cam-crm-v2'), label=strings('cam_crm'),
        clocks=h(51) + cells(51), reg=cells(0xadcb000, 0x1e00, 0xadcce00, 0x400, 0xadcd200, 0x400,
                                            0xadcd600, 0x2000, 0xadcf600, 0x700, 0xadcfd00, 0x100),
        **{'reg-names': strings('base', 'crm_b', 'crm_b_pt', 'crm_c', 'crm_v', 'common')})
    put(clk.DISPLAY_CRMC, compatible=strings('syscon'), phandle=h(18), reg=cells(0xaf27800, 0x2000))
    put(clk.DISPLAY_CRM, compatible=strings('qcom,disp-crm-v2'), label=strings('disp_crm'),
        clocks=h(15) + cells(6), reg=cells(0xaf21000, 0x6000, 0xaf27000, 0x400, 0xaf27400, 0x400,
                                           0xaf27800, 0x2000, 0xaf29800, 0x700, 0xaf29f00, 0x100),
        **{'reg-names': strings('base', 'crm_b', 'crm_b_pt', 'crm_c', 'crm_v', 'common')})
    for handle, path, resource, name, parent in (
            (21, clk.MX, 'mx', 'pm_v8f_s8_level', None), (22, clk.MM, 'mmcx', 'pm_v8i_s3_level', 25),
            (23, clk.MXC, 'mxc', 'pm_v8i_s6_level', None),
            (24, clk.VOTER, 'mxc', 'pm_v8i_s6_mmcx_voter_level', 22),
            (25, clk.CX, 'cx', 'pm_v6j_s1_mmcx_sup_level', None)):
        put(path.rsplit('/', 1)[0], compatible=strings('qcom,rpmh-arc-regulator'),
            **{'qcom,resource-name': strings(resource + '.lvl')})
        put(path, phandle=h(handle), **{'regulator-name': strings(name), 'qcom,set': cells(3)})
        if parent:
            nodes[path][name + '-parent-supply'] = h(parent)

    for handle, path, name, addr, size, selector, rails in (
            (51, clk.CAM, 'camcc', 0xade0000, 0x20000, 6, {'mm': 22, 'mx': 21, 'mxc': 23}),
            (52, clk.BIST, 'cambistmclkcc', 0x1760000, 0x6000, 5, {'mx': 21}),
            (53, clk.EVA, 'evacc', 0xabf0000, 0x10000, 17, {'mm': 22, 'mxc': 23}),
            (15, clk.DISPLAY, 'dispcc', 0xaf00000, 0x20000, 15, {'mm': 22, 'mx': 21}),
            (167, clk.VIDEO, 'videocc', 0xaaf0000, 0x10000, 167, {'mm': 22, 'mxc': 23, 'mm_mxc_voter': 24})):
        if path not in (clk.CAM, clk.DISPLAY) and version == 2:
            name += '-v2'
        names = ['bi_tcxo', 'sleep_clk', 'iface']
        raw = h(1) + cells(0)
        if path != clk.BIST:
            names.insert(1, 'bi_tcxo_ao')
            raw += h(1) + cells(1)
        put(path, compatible=strings('qcom,sun-' + name, 'syscon'), phandle=h(handle),
            clocks=raw + h(6) + h(5) + cells(selector), reg=cells(addr, size),
            **{'reg-name': strings('cc_base'), 'clock-names': strings(*names),
               '#clock-cells': cells(1), '#reset-cells': cells(1)},
            **{'vdd_' + k + '-supply': h(v) for k, v in rails.items()})
    nodes[clk.CAM]['qcom,cam_crm-crmc'] = h(17)
    nodes[clk.VIDEO]['#power-domain-cells'] = cells(1)
    nodes[clk.DISPLAY].update({'#power-domain-cells': cells(1), 'qcom,disp_crm-crmc': h(18)})
    put(clk.DISPLAY_MX, compatible=strings('qcom,sun-dispcc_mx'), phandle=h(55),
        clocks=h(1) + cells(0) + h(6),
        **{'clock-names': strings('bi_tcxo', 'sleep_clk'), '#clock-cells': cells(1)})
    return nodes


class ClockTests(unittest.TestCase):
    def test_both_revisions_and_renumbered_phandles(self):
        for rev in (1, 2):
            for offset in (0, 0x31400):
                nodes = fixture(rev, offset)
                before = deepcopy(nodes)
                self.assertEqual(clk.check_clocks(nodes, active),
                                 dict(revision=rev, controllers=5, display_mx=1, clock_inputs=21, supply_links=11))
                self.assertEqual(clk.negative_checks(nodes, active), 50)
                self.assertEqual(nodes, before)

    def test_reject_competing_and_mixed_revisions(self):
        nodes = fixture(2)
        nodes['/soc/extra'] = {'compatible': strings('qcom,sun-evacc')}
        with self.assertRaisesRegex(ValueError, 'competing'):
            clk.check_clocks(nodes, active)
        nodes['/soc/extra']['status'] = strings('disabled')
        clk.check_clocks(nodes, active)
        nodes['/']['qcom,msm-id'] = fixture(1)['/']['qcom,msm-id']
        with self.assertRaisesRegex(ValueError, 'compatible'):
            clk.check_clocks(nodes, active)

    def test_reject_dangling_handles_and_missing_or_wrong_providers(self):
        for path in (clk.CAM, clk.RPMH, clk.GCC, clk.MM, clk.CX, clk.CRMC, clk.CRM, '/soc/clocks',
                     clk.DISPLAY, clk.DISPLAY_MX, clk.DISPLAY_CRM, clk.DISPLAY_CRMC):
            with self.subTest(path=path), self.assertRaises(ValueError):
                nodes = fixture(1)
                del nodes[path]
                clk.check_clocks(nodes, active)
        for path, key, value in (
                (clk.MX, 'phandle', cells(0xffffffff)), (clk.GCC, 'linux,phandle', cells(2)),
                (clk.VIDEO, 'clocks', cells(1, 0, 1, 1, 6, 0, 5, 167)),
                (clk.CAM, 'clocks', cells(1, 0, 1, 1, 6, 5, 6) + b'\0'),
                (clk.CRM, 'clocks', cells(51, 52)), (clk.CRM, 'reg', bytes(48)),
                (clk.MXC, 'regulator-name', strings('pm_v8i_s3_level')),
                (clk.BIST, 'vdd_mm-supply', cells(22)),
                (clk.DISPLAY_CRM, 'clocks', cells(15, 7)), (clk.DISPLAY_MX, 'clocks', cells(1, 0, 6, 0)),
                (clk.DISPLAY, 'qcom,disp_crm-crmc', cells(17)),
                (clk.VOTER, 'pm_v8i_s6_mmcx_voter_level-parent-supply', cells(23))):
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                nodes = fixture(2)
                nodes[path][key] = value
                clk.check_clocks(nodes, active)


class ClockStageTests(unittest.TestCase):
    def test_runtime_pm_and_placement(self):
        from unittest.mock import patch
        cfg = '\n'.join('CONFIG_SM_' + name.upper() + '=m' for name in clk.CLOCK_MODULES)
        suppliers = ['clk_qcom', 'clk_rpmh', 'rpmh_regulator', 'gcc_sun', 'crm_v2']
        order = suppliers + list(clk.CLOCK_MODULES)
        plan = {'partitions': {'vendor_boot': order, 'vendor_dlkm': []}}
        modules = {name: dict(path='/out/drivers/clk/qcom/' + name.replace('_', '-') + '.ko',
                              depends=['clk_qcom'], softdep=[]) for name in clk.CLOCK_MODULES}
        symbols = {name: set(clk.CLOCK_PM) for name in clk.CLOCK_MODULES}
        symbols['dispcc_sun'].update(clk.DISPLAY_IMPORTS)

        def check():
            clk.check_clock_modules(cfg, plan, {'modules': modules})

        def info(path):
            name = path.stem.replace('-', '_')
            return {'name': [name]}, dict.fromkeys(symbols[name])

        with patch('verify_annibale_modules.module_info', info):
            check()
            for supplier in suppliers:
                order.remove(supplier)
                with self.assertRaisesRegex(ValueError, 'display clock supplier'):
                    check()
                order.append(supplier)
                with self.assertRaisesRegex(ValueError, 'display clock supplier'):
                    check()
                order.insert(0, order.pop())
            for symbol in clk.DISPLAY_IMPORTS:
                symbols['dispcc_sun'].remove(symbol)
                with self.assertRaisesRegex(ValueError, 'display MX or CRM'):
                    check()
                symbols['dispcc_sun'].add(symbol)
            for name in clk.CLOCK_MODULES:
                for sym in sorted(clk.CLOCK_PM):
                    symbols[name].remove(sym)
                    with self.assertRaisesRegex(ValueError, 'PM interface'):
                        check()
                    symbols[name].add(sym)
                plan['partitions']['vendor_dlkm'].append(name)
                with self.assertRaisesRegex(ValueError, 'placement'):
                    check()
                plan['partitions']['vendor_dlkm'].clear()
                modules[name]['depends'].append('extra')
                with self.assertRaisesRegex(ValueError, 'source or dependency'):
                    check()
                modules[name]['depends'].pop()
            check()


if __name__ == '__main__':
    unittest.main()
