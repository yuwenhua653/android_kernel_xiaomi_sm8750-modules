# SPDX-License-Identifier: GPL-2.0-only
"""Inventory unselected auxiliary Annibale bindings in a merged device tree.

Only DT properties are inspected. A match does not establish VM authorization,
physical fuse state, debug access, or whether any driver should be loaded.
"""
import struct

VM = '/soc/tlmm-vm-mem-access'
TUI = VM + '/tuivm'
TLMM = '/soc/pinctrl@f000000'
ADSP = '/soc/remoteproc-adsp@03000000'
EDGE = ADSP + '/glink-edge'
ENDPOINT = EDGE + '/qcom,pmic_glink_log_rpmsg'
CHANNEL = b'PMIC_LOGS_ADSP_APPS\0'
LOG = '/soc/qcom,pmic_glink_log'
BATTERY = LOG + '/qcom,battery_debug'
ULOG = LOG + '/qcom,charger_ulog_glink'
GLINK = LOG + '/qcom,pmic_glink_debug'
BUS = GLINK + '/spmi@0'
BRIDGE = BUS + '/qcom,pmih010x-debug@7'
I2C = GLINK + '/i2c@106'
I2C_CHIPS = {0x3b: 'idt9418', 0x68: 'smb1501', 0x69: 'smb1501'}
I2C_PATHS = tuple(f'{I2C}/qcom,{name}@{addr:x}' for addr, name in I2C_CHIPS.items())
SPMI = '/soc/qcom,spmi@c42d000'
ARB = '/soc/spmi-debug@10b14000'
AOSS = '/soc/power-controller@c300000'
PINS = (86, 87, 98, 97, 48, 49, 50, 51, 161, 162, 100, 28, 29, 30, 31, 88)
BINDINGS = {
    'gh_tlmm_vm_mem_access': (VM, 'qcom,tlmm-vm-mem-access'),
    'pmic_glink_debug': (GLINK, 'qcom,pmic-glink-debug'),
    'spmi_pmic_arb_debug': (ARB, 'qcom,spmi-pmic-arb-debug'),
    'qti_battery_debug': (BATTERY, 'qcom,battery-debug'),
    'charger_ulog_glink': (ULOG, 'qcom,charger-ulog-glink'),
    'qcom_i2c_pmic': (I2C_PATHS, 'qcom,i2c-pmic'),
}
# The PMIC GLINK driver also matches two direct bus aliases. Neither is
# declared on Annibale. Both buses are children of a single GLINK client.
BUS_ALIASES = ('qcom,spmi-glink-debug', 'qcom,i2c-glink-debug')
ALIASES = {kind.encode(): (path,) if isinstance(path, str) else path
           for path, kind in BINDINGS.values()}
ALIASES.update({kind.encode(): () for kind in BUS_ALIASES})
SPMI_CHIPS = {0: 'pmk8550', 1: 'pm8550', 3: 'pm8550ve', 4: 'pmd802x',
              5: 'pm8550vs', 6: 'pm8550ve', 7: 'pmih010x', 8: 'pm8550ve',
              9: 'pm8550vs', 10: 'pmr735d', 12: 'pm8010', 13: 'pm8010'}


def cells(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def check_aux_aliases(name, aliases):
    """Check one unstripped or installed module's raw .modinfo aliases."""
    if name not in BINDINGS:
        raise ValueError('not an auxiliary module: ' + name)
    kinds = [BINDINGS[name][1]]
    if name == 'pmic_glink_debug':
        kinds.extend(BUS_ALIASES)
    expected = ['of:N*T*C' + kind + suffix for kind in kinds for suffix in ('', 'C*')]
    if name == 'spmi_pmic_arb_debug':
        expected.append('platform:spmi_pmic_arb_debug')
    # These three have internal OF match tables but no exported OF aliases.
    if name == 'qcom_i2c_pmic':
        expected = ['i2c:i2c_pmic', 'i2c:i2c-pmic']
    if name in ('qti_battery_debug', 'charger_ulog_glink'):
        expected = []
    if sorted(aliases) != sorted(expected):
        raise ValueError('changed auxiliary module aliases: ' + name)


def check_aux(nodes):
    def require(path, **values):
        if path not in nodes or nodes[path].get('status', b'okay\0') not in (b'ok\0', b'okay\0'):
            raise ValueError('missing or disabled auxiliary node: ' + path)
        for key, value in values.items():
            if nodes[path].get(key) != value:
                raise ValueError(f'{path}: unexpected {key}')

    require('/')
    require('/soc', **{'#address-cells': cells(1), '#size-cells': cells(1)})
    for kind, paths in ALIASES.items():
        for path in paths:
            require(path, compatible=kind + b'\0')
    handles = {}
    providers = (TLMM, SPMI, BRIDGE, AOSS)
    for path in providers:
        ref = nodes.get(path, {}).get('phandle', b'')
        if len(ref) != 4 or ref in (bytes(4), b'\xff' * 4) or ref in handles:
            raise ValueError('invalid auxiliary supply handle: ' + path)
        handles[ref] = path

    require(TLMM, compatible=b'qcom,sun-tlmm\0',
            **{'gpio-controller': b'', '#gpio-cells': cells(2),
               'qcom,gpios-reserved': cells(36, 37, 38, 39, 74)})
    require(VM, **{'qcom,master': b'', 'qcom,rm-mem-handle': None, 'tlmm-vm-gpio-list': None})
    pins = b''.join(nodes[TLMM]['phandle'] + cells(pin, 0) for pin in PINS)
    require(TUI, **{'qcom,vmid': cells(45), 'qcom,label': cells(8), 'tlmm-vm-gpio-list': pins})

    require(SPMI, compatible=b'qcom,spmi-pmic-arb\0',
            **{'qcom,bus-id': cells(0), 'qcom,channel': cells(0), 'qcom,ee': cells(0)})
    require(ADSP, compatible=b'qcom,sun-adsp-pas\0')
    require(EDGE, label=b'adsp\0', transport=b'smem\0',
            **{'qcom,remote-pid': cells(2), 'qcom,glink-label': b'lpass\0'})
    require(ENDPOINT, **{'qcom,glink-channels': CHANNEL})
    require(LOG, compatible=b'qcom,qti-pmic-glink\0', **{'qcom,pmic-glink-channel': CHANNEL})
    supply = nodes[SPMI]['phandle']
    require(GLINK, **{'depends-on-supply': supply, '#address-cells': cells(1), '#size-cells': cells(0)})
    require(BUS, reg=cells(0), **{'#address-cells': cells(2), '#size-cells': cells(0),
                                  'qcom,bus-type': None})
    require(BRIDGE, compatible=b'qcom,spmi-pmic\0', reg=cells(7, 0), **{'qcom,can-sleep': b''})
    require(I2C, reg=cells(0x106), **{'#address-cells': cells(1), '#size-cells': cells(0),
                                      'qcom,bus-type': b'i2c\0'})
    children = {VM: {TUI}, GLINK: {BUS, I2C}, BUS: {BRIDGE}, I2C: set(I2C_PATHS), ARB: set()}
    # The I2C PMIC driver takes a different IRQ initialization path when
    # interrupt-controller is present. All three Annibale endpoints are leaves.
    for addr, path in zip(I2C_CHIPS, I2C_PATHS):
        require(path, reg=cells(addr), **{'qcom,can-sleep': b'', 'interrupt-controller': None})
        children[path] = set()

    require(AOSS, compatible=b'qcom,aoss-qmp\0', **{'#clock-cells': cells(0)})
    require(ARB, reg=cells(0x10b14000, 0x60, 0x221c8784, 4), clocks=nodes[AOSS]['phandle'],
            **{'reg-names': b'core\0fuse\0', 'clock-names': b'core_clk\0',
               'qcom,fuse-enable-bit': cells(18), 'qcom,fuse-disable-bit': None,
               'depends-on-supply': supply, 'depends-on2-supply': nodes[BRIDGE]['phandle'],
               '#address-cells': cells(2), '#size-cells': cells(0)})
    for addr, name in SPMI_CHIPS.items():
        path = f'{ARB}/{name}@{addr:x}'
        children[ARB].add(path)
        require(path, compatible=b'qcom,spmi-pmic\0', reg=cells(addr, 0), **{'qcom,can-sleep': b''})

    for path, props in nodes.items():
        parent = path.rpartition('/')[0]
        if parent in children and path not in children[parent]:
            raise ValueError('unexpected auxiliary child: ' + path)
        for key in ('phandle', 'linux,phandle', 'ibm,phandle'):
            if key in props:
                owner = handles.get(props[key][:4])
                if (owner and owner != path) or (path in providers and props[key] != props['phandle']):
                    raise ValueError('conflicting auxiliary handle: ' + path)
        for kind in props.get('compatible', b'').lower().split(b'\0'):
            if kind in ALIASES and path not in ALIASES[kind]:
                raise ValueError('unexpected auxiliary binding: ' + path)
        for key, expected in (('qcom,glink-channels', ENDPOINT), ('qcom,pmic-glink-channel', LOG)):
            if key in props and path != expected and CHANNEL[:-1] in props[key].split(b'\0'):
                raise ValueError('duplicate PMIC GLINK channel: ' + path)

    result = {name: {'path': path, 'compatible': kind}
              for name, (path, kind) in BINDINGS.items() if isinstance(path, str)}
    for name in ('qti_battery_debug', 'charger_ulog_glink'):
        result[name].update(parent=LOG, endpoint=ENDPOINT)
    result['qcom_i2c_pmic'] = {'paths': list(I2C_PATHS), 'compatible': BINDINGS['qcom_i2c_pmic'][1],
                                'parent': I2C, 'controller': GLINK}
    result['gh_tlmm_vm_mem_access'].update(gpio_provider=TLMM, gpio_count=len(PINS), guest=TUI)
    result['pmic_glink_debug'].update(parent=LOG, endpoint=ENDPOINT, supply=SPMI,
                                      spmi_children=1, i2c_children=len(I2C_CHIPS))
    result['spmi_pmic_arb_debug'].update(supplies=[SPMI, BRIDGE], clock=AOSS,
                                        spmi_children=len(SPMI_CHIPS), fuse_state='unknown')
    return result


def check_aux_rejections(nodes):
    """Check synthetic changes to private node copies, leaving the original tree intact."""
    check_aux(nodes)
    cases = [(path, 'status', b'disabled\0') for path in
             ('/', '/soc', VM, TUI, TLMM, ADSP, EDGE, ENDPOINT, LOG, GLINK, BUS,
              BRIDGE, I2C, ARB, AOSS, SPMI, BATTERY, ULOG, *I2C_PATHS)]
    cases += [(BATTERY, 'compatible', b'qcom,charger-ulog-glink\0'),
              (ULOG, 'compatible', b'qcom,battery-debug\0'),
              (I2C_PATHS[0], 'interrupt-controller', b'')]
    cases += [(VM, 'qcom,master', cells(0)), (TUI, 'qcom,label', cells(0)),
              (TUI, 'qcom,vmid', cells(0)), (TUI, 'tlmm-vm-gpio-list', bytes(12)),
              (TLMM, '#gpio-cells', cells(1)), (SPMI, 'qcom,bus-id', cells(1)),
              (LOG, 'qcom,pmic-glink-channel', b'wrong\0'), (GLINK, 'depends-on-supply', bytes(4)),
              (I2C, 'qcom,bus-type', b'wrong\0'), (BRIDGE, 'reg', cells(7, 1)),
              (ARB, 'qcom,fuse-enable-bit', b''), (ARB, 'depends-on2-supply', bytes(4)),
              (ARB, 'clocks', nodes[AOSS]['phandle'] + cells(0)), (AOSS, '#clock-cells', cells(1)),
              ('/soc/duplicate', 'compatible', b'qcom,spmi-glink-debug\0'),
              ('/soc/duplicate', 'phandle', nodes[SPMI]['phandle'])]
    for path, key, value in cases:
        trial = {**nodes, path: {**nodes.get(path, {}), key: value}}
        try:
            check_aux(trial)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid {path} {key}')
    return len(cases)
