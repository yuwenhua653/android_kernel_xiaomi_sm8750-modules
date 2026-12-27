# SPDX-License-Identifier: GPL-2.0-only
"""Check the five Sun multimedia clock controllers and display MX child."""
import struct


RSC = '/soc/rsc@16500000'
DRV = RSC + '/drv@2'
RPMH = DRV + '/clock-controller'
SLEEP = '/soc/clocks/sleep_clk'
GCC = '/soc/clock-controller@100000'
CRM = '/soc/crm@adcb000'
CRMC = '/soc/syscon@0adcd600'
CAM = '/soc/clock-controller@ade0000'
BIST = '/soc/clock-controller@1760000'
EVA = '/soc/clock-controller@abf0000'
VIDEO = '/soc/clock-controller@aaf0000'
DISPLAY = '/soc/clock-controller@af00000'
DISPLAY_MX = DISPLAY + '/clock-controller@af02000'
DISPLAY_CRM = '/soc/crm@af21000'
DISPLAY_CRMC = '/soc/syscon@af27800'
MX = DRV + '/rpmh-regulator-mxlvl/regulator-vdd-mxa-level'
MM = DRV + '/rpmh-regulator-mmcxlvl/regulator-pm-v8i-s3-level'
MXC = DRV + '/rpmh-regulator-mxclvl/regulator-pm-v8i-s6-level'
VOTER = DRV + '/rpmh-regulator-mxclvl/regulator-pm-v8i-s6-mmcx-voter-level'
CX = DRV + '/rpmh-regulator-cxlvl/regulator-pm-v6j-s1-mmcx-sup-level'

# GCC selectors are GCC_{CAMERA,CAM_BIST_MCLK,EVA,VIDEO,DISP}_AHB_CLK in gcc-sun.h.
CONTROLLERS = {
    CAM: ('camcc', 0x20000, 6, {'vdd_mm': MM, 'vdd_mx': MX, 'vdd_mxc': MXC}),
    BIST: ('cambistmclkcc', 0x6000, 5, {'vdd_mx': MX}),
    EVA: ('evacc', 0x10000, 17, {'vdd_mm': MM, 'vdd_mxc': MXC}),
    VIDEO: ('videocc', 0x10000, 167, {'vdd_mm': MM, 'vdd_mxc': MXC, 'vdd_mm_mxc_voter': VOTER}),
    DISPLAY: ('dispcc', 0x20000, 15, {'vdd_mm': MM, 'vdd_mx': MX}),
}
RAILS = {
    MX: ('mx.lvl', 'pm_v8f_s8_level', None),
    MXC: ('mxc.lvl', 'pm_v8i_s6_level', None),
    VOTER: ('mxc.lvl', 'pm_v8i_s6_mmcx_voter_level', MM),
    MM: ('mmcx.lvl', 'pm_v8i_s3_level', CX),
    CX: ('cx.lvl', 'pm_v6j_s1_mmcx_sup_level', None),
}


def cells(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def strings(*values):
    return b''.join(s.encode() + b'\0' for s in values)


def require(ok, detail):
    if not ok:
        raise ValueError('Annibale media clocks: ' + detail)


def check_clocks(nodes, active):
    """Check DT bindings and references only, without inferring runtime probe success."""
    def check(path, **props):
        require(path in nodes, path)
        try:
            enabled = active(nodes, path)
        except KeyError as exc:
            raise ValueError('missing parent of ' + path) from exc
        require(enabled, 'disabled ' + path)
        for key, expected in props.items():
            require(nodes[path].get(key) == expected, path + '/' + key)

    check('/', **{'qcom,board-id': cells(0x40008, 0), 'xiaomi,miboard-id': cells(11, 0)})
    msm_id = nodes['/'].get('qcom,msm-id')
    versions = {cells(618, v, 639, v, 0x100026a, v, 0x100027f, v): v >> 16
                for v in (0x10000, 0x20000)}
    require(msm_id in versions, 'SoC identity or revision')
    revision = versions[msm_id]
    check('/soc', **{'#address-cells': cells(1), '#size-cells': cells(1)})

    # Match both generations, even when an extra node has the other revision.
    kinds = {('qcom,sun-' + name + suffix).encode(): path
             for path, (name, *_) in CONTROLLERS.items() for suffix in ('', '-v2')}
    kinds[b'qcom,sun-dispcc_mx'] = DISPLAY_MX
    handles = {}
    invalid = (cells(0), cells(0xffffffff))
    for path, props in nodes.items():
        handle = props.get('phandle', props.get('linux,phandle'))
        if handle is not None:
            if (len(handle) != 4 or handle in invalid or handle in handles
                    or props.get('linux,phandle', handle) != handle):
                raise ValueError('invalid phandle on ' + path)
            handles[handle] = path
        compat = props.get('compatible', b'')
        if b'qcom,sun-' in compat:
            for value in compat.split(b'\0'):
                expected = kinds.get(value)
                if expected and expected != path:
                    require(not active(nodes, path), 'competing controller ' + path)

    def ref(path):
        props = nodes.get(path, {})
        handle = props.get('phandle', props.get('linux,phandle'))
        require(handles.get(handle) == path, 'missing phandle on ' + path)
        return handle

    check(RSC, compatible=strings('qcom,rpmh-rsc'))
    check(DRV, **{'qcom,drv-id': cells(2)})
    check(RPMH, compatible=strings('qcom,sun-rpmh-clk'), **{'#clock-cells': cells(1)})
    check(GCC, compatible=strings('qcom,sun-gcc', 'syscon'), reg=cells(0x100000, 0x1f4200),
          **{'#clock-cells': cells(1)})
    check(SLEEP, compatible=strings('fixed-clock'),
          **{'#clock-cells': cells(0), 'clock-frequency': cells(32000),
             'clock-output-names': strings('sleep_clk')})

    def inputs(path):
        # Only the first cell of a specifier is a phandle. A selector can be
        # numerically equal to a real phandle. The fixed sleep clock takes none.
        raw = nodes[path].get('clocks', b'')
        pos, result = 0, []
        while pos < len(raw):
            provider = handles.get(raw[pos:pos + 4])
            require(provider in (RPMH, SLEEP, GCC), 'unexpected clock source on ' + path)
            pos += 4
            width = int.from_bytes(nodes[provider]['#clock-cells'], 'big')
            require(pos + 4 * width <= len(raw), 'truncated clocks on ' + path)
            result.append((provider, raw[pos:pos + 4 * width]))
            pos += 4 * width
        return result

    for rail, (resource, name, parent) in RAILS.items():
        check(rail.rsplit('/', 1)[0], compatible=strings('qcom,rpmh-arc-regulator'),
              **{'qcom,resource-name': strings(resource)})
        check(rail, **{'regulator-name': strings(name), 'qcom,set': cells(3)})
        expected = {} if parent is None else {name + '-parent-supply': ref(parent)}
        require({k: v for k, v in nodes[rail].items() if k.endswith('-supply')} == expected,
                'regulator chain on ' + rail)

    count = 0
    for path, (name, size, iface, supplies) in CONTROLLERS.items():
        suffix = '-v2' if revision == 2 and path in (BIST, EVA, VIDEO) else ''
        clocks = [('bi_tcxo', RPMH, cells(0))]
        if path != BIST:
            clocks.append(('bi_tcxo_ao', RPMH, cells(1)))
        clocks.extend([('sleep_clk', SLEEP, b''), ('iface', GCC, cells(iface))])
        check(path, compatible=strings('qcom,sun-' + name + suffix, 'syscon'),
              reg=cells(int(path.split('@')[1], 16), size),
              **{'reg-name': strings('cc_base'), '#clock-cells': cells(1), '#reset-cells': cells(1),
                 'clock-names': strings(*(c[0] for c in clocks))})
        ref(path)
        require(inputs(path) == [(p, args) for _, p, args in clocks], 'clock inputs on ' + path)
        require({k: v for k, v in nodes[path].items() if k.endswith('-supply')} ==
                {k + '-supply': ref(p) for k, p in supplies.items()}, 'supplies on ' + path)
        count += len(clocks)
    check(VIDEO, **{'#power-domain-cells': cells(1)})
    check(DISPLAY, **{'#power-domain-cells': cells(1), 'qcom,disp_crm-crmc': ref(DISPLAY_CRMC)})
    # The MX driver reuses the parent's regmap. The unit address alone does
    # not identify an independent register region or a separate supply.
    check(DISPLAY_MX, compatible=strings('qcom,sun-dispcc_mx'),
          **{'clock-names': strings('bi_tcxo', 'sleep_clk'), '#clock-cells': cells(1)})
    ref(DISPLAY_MX)
    require(not any(k == 'reg' or k.endswith('-supply') for k in nodes[DISPLAY_MX]),
            'unexpected independent resources on ' + DISPLAY_MX)
    require(inputs(DISPLAY_MX) == [(RPMH, cells(0)), (SLEEP, b'')], 'display MX clock inputs')
    count += 2
    check(DISPLAY_CRMC, compatible=strings('syscon'), reg=cells(0xaf27800, 0x2000))
    check(DISPLAY_CRM, compatible=strings('qcom,disp-crm-v2'), label=strings('disp_crm'),
          clocks=ref(DISPLAY) + cells(6),
          **{'reg-names': strings('base', 'crm_b', 'crm_b_pt', 'crm_c', 'crm_v', 'common')})
    regions = nodes[DISPLAY_CRM].get('reg', b'')
    require(len(regions) == 48 and regions[24:32] == nodes[DISPLAY_CRMC]['reg'], 'display CRM window')
    check(CRMC, compatible=strings('syscon'), reg=cells(0xadcd600, 0x2000))
    check(CAM, **{'qcom,cam_crm-crmc': ref(CRMC)})
    # The syscon and the fourth CRM resource describe the same register range.
    check(CRM, compatible=strings('qcom,cam-crm-v2'), label=strings('cam_crm'),
          clocks=ref(CAM) + cells(51),
          **{'reg-names': strings('base', 'crm_b', 'crm_b_pt', 'crm_c', 'crm_v', 'common')})
    regions = nodes[CRM].get('reg', b'')
    require(len(regions) == 48 and regions[24:32] == nodes[CRMC]['reg'], 'camera CRM window')
    return {'revision': revision, 'controllers': len(CONTROLLERS), 'display_mx': 1, 'clock_inputs': count,
            'supply_links': sum(len(s) for _, _, _, s in CONTROLLERS.values())}


def negative_checks(nodes, active):
    """Exercise the actual merged data without changing the original tree."""
    raw = nodes[CAM]['clocks']
    cases = [
        ('/', 'qcom,msm-id', nodes['/']['qcom,msm-id'][:-8]),
        (RPMH, 'phandle', nodes[GCC]['phandle']),
        (GCC, '#clock-cells', cells(0)), (SLEEP, '#clock-cells', cells(1)),
        (SLEEP, 'clock-frequency', cells(32768)), (RPMH, '#clock-cells', cells(2)),
        (DRV, 'status', strings('disabled')), (MXC, 'status', strings('disabled')),
        (CAM, 'clock-names', nodes[BIST]['clock-names']), (CAM, 'clocks', raw[:-4]),
        (CAM, 'clocks', raw + cells(0)), (CAM, 'clocks', raw[8:16] + raw[:8] + raw[16:]),
        (BIST, 'clocks', nodes[BIST]['clocks'][:-4] + cells(6)),
        (EVA, 'vdd_mxc-supply', nodes[CAM]['vdd_mx-supply']),
        (VIDEO, 'vdd_mm_mxc_voter-supply', nodes[VIDEO]['vdd_mxc-supply']),
        (MM, 'pm_v8i_s3_level-parent-supply', nodes[CAM]['vdd_mx-supply']),
        (VIDEO, '#power-domain-cells', cells(0)), (CRM, 'clocks', cells(0, 51)),
        (CRMC, 'reg', cells(0xadcd600, 0x1000)), (CAM, 'qcom,cam_crm-crmc', cells(0)),
        (DISPLAY, 'clocks', nodes[CAM]['clocks']), (DISPLAY, '#power-domain-cells', cells(0)),
        (DISPLAY, 'vdd_mm-supply', nodes[DISPLAY]['vdd_mx-supply']),
        (DISPLAY, 'qcom,disp_crm-crmc', nodes[CAM]['qcom,cam_crm-crmc']),
        (DISPLAY_MX, 'compatible', strings('qcom,sun-dispcc_mx-v2')),
        (DISPLAY_MX, 'status', strings('disabled')), (DISPLAY_MX, '#clock-cells', cells(0)),
        (DISPLAY_MX, 'reg', cells(0xaf02000, 0x1000)),
        (DISPLAY_MX, 'vdd_mx-supply', nodes[DISPLAY]['vdd_mx-supply']),
        (DISPLAY_MX, 'clock-names', strings('sleep_clk', 'bi_tcxo')),
        (DISPLAY_MX, 'clocks', nodes[DISPLAY_MX]['clocks'][:4] + cells(1) + nodes[DISPLAY_MX]['clocks'][8:]),
        (DISPLAY_CRMC, 'reg', nodes[CRMC]['reg']), (DISPLAY_CRM, 'clocks', nodes[CRM]['clocks']),
        (DISPLAY_CRM, 'reg', nodes[CRM]['reg']), (DISPLAY_CRM, 'label', strings('cam_crm')),
    ]
    for path, (name, *_) in CONTROLLERS.items():
        suffix = '' if b'-v2\0' in nodes[path]['compatible'] else '-v2'
        cases.extend([(path, 'compatible', strings('qcom,sun-' + name + suffix, 'syscon')),
                      (path, '#clock-cells', cells(0)), (path, 'reg', cells(0, 0x10000))])
    for path, prop, value in cases:
        changed = {**nodes, path: {**nodes[path], prop: value}}
        try:
            check_clocks(changed, active)
        except ValueError:
            continue
        raise ValueError('accepted bad ' + path + '/' + prop)
    return len(cases)


CLOCK_MODULES = ('camcc_sun', 'cambistmclkcc_sun', 'evacc_sun', 'videocc_sun', 'dispcc_sun')
CLOCK_PM = frozenset(('__pm_runtime_idle', '__pm_runtime_resume',
                      'qcom_cc_really_probe', 'qcom_cc_runtime_init', 'qcom_cc_sync_state',
                      'qcom_cc_runtime_resume', 'qcom_cc_runtime_suspend'))
DISPLAY_IMPORTS = frozenset(('devm_of_platform_populate', 'dev_get_regmap', 'clk_pongo_elu_pll_configure',
                             'clk_rcg2_crmb_ops', '__platform_driver_register', 'platform_driver_unregister'))


def check_clock_modules(config, plan, verified):
    from pathlib import Path
    from verify_annibale_modules import module_info

    parts = plan['partitions']
    lines = config.splitlines()
    for name in CLOCK_MODULES:
        option = 'CONFIG_SM_' + name.upper() + '='
        require([s for s in lines if s.startswith(option)] == [option + 'm'], option)
        require(parts['vendor_boot'].count(name) == 1 and
                sum(part.count(name) for part in parts.values()) == 1, name + ' placement')
        entry = verified['modules'][name]
        path = Path(entry['path'])
        source = '/drivers/clk/qcom/' + name.replace('_', '-') + '.ko'
        require(path.as_posix().endswith(source) and entry['depends'] == ['clk_qcom']
                and not entry['softdep'], name + ' source or dependency')
        info, imports = module_info(path)
        require(info['name'] == [name] and CLOCK_PM.issubset(imports), name + ' PM interface')
        if name == 'dispcc_sun':
            require(DISPLAY_IMPORTS.issubset(imports), 'display MX or CRM interface')
            order = parts['vendor_boot']
            for supplier in ('clk_qcom', 'clk_rpmh', 'rpmh_regulator', 'gcc_sun', 'crm_v2'):
                require(order.count(supplier) == 1 and order.index(supplier) < order.index(name),
                        'missing or late display clock supplier ' + supplier)
