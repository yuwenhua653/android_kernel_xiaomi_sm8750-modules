# SPDX-License-Identifier: GPL-2.0-only
"""Validate the Sun ADSP sleep monitor and its DT policy on Annibale."""
import struct

SLEEPMON = '/soc/adsp-sleepmon'
ADSP = '/soc/remoteproc-adsp@03000000'
BINDINGS = {SLEEPMON: b'qcom,adsp-sleepmon', ADSP: b'qcom,sun-adsp-pas'}
HANDLES = ('phandle', 'linux,phandle', 'ibm,phandle')
PANIC = ('qcom,enable_panic_lpm', 'qcom,enable_panic_lpi',
         'qcom,enable_adsp_panic_lpm', 'qcom,enable_adsp_panic_lpi',
         'qcom,enable_adsp_panic_lpm_overall')
TIMING = ('qcom,wait_time_lpm', 'qcom,wait_time_lpi',
          'qcom,wait_time_lpm_overall', 'qcom,min_required_resumes')


def check_sleepmon(nodes):
    """Check the fully resolved provider, independent of phandle numbering."""
    for path in ('/', '/soc', SLEEPMON, ADSP):
        if path not in nodes or nodes[path].get('status', b'okay\0') not in (b'okay\0', b'ok\0'):
            raise ValueError('missing or disabled ADSP sleep monitor path: ' + path)
    monitor, provider = nodes[SLEEPMON], nodes[ADSP]
    # of_property_read_bool() treats even a zero-valued cell as enabled.
    for key in PANIC + TIMING:
        if key in monitor:
            raise ValueError('unexpected ADSP sleep monitor policy: ' + key)
    if provider.get('reg') != struct.pack('>II', 0x03000000, 0x10000):
        raise ValueError('wrong ADSP PAS register range')
    handle = provider.get('phandle', b'')
    if (len(handle) != 4 or handle in (bytes(4), b'\xff' * 4)
            or monitor.get('qcom,rproc-handle') != handle):
        raise ValueError('invalid ADSP remote processor reference')
    for path, kind in BINDINGS.items():
        if nodes[path].get('compatible') != kind + b'\0':
            raise ValueError('wrong ADSP sleep monitor binding: ' + path)
    # Linux can use legacy handle properties when unflattening a tree.
    # Reject conflicting handles even if the other node is disabled.
    for path, props in nodes.items():
        for key in HANDLES:
            if key not in props:
                continue
            if path == ADSP and props[key] != handle:
                raise ValueError('conflicting ADSP phandle: ' + key)
            if path != ADSP and props[key][:4] == handle:
                raise ValueError('ambiguous ADSP phandle: ' + path)
        if path not in BINDINGS and 'compatible' in props:
            # of_compat_cmp uses strcasecmp on arm64, including fallback strings.
            kinds = props['compatible'].lower().split(b'\0')
            if any(kind in kinds for kind in BINDINGS.values()):
                raise ValueError('duplicate ADSP sleep monitor binding: ' + path)
    return {'path': SLEEPMON, 'remoteproc': ADSP, 'panic_overrides': [],
            'timing_overrides': [], 'hardware_verified': False}


def check_sleepmon_rejections(nodes):
    """Exercise policy and identity checks without editing the supplied tree."""
    check_sleepmon(nodes)
    handle = nodes[ADSP]['phandle']
    cases = [(SLEEPMON, key, b'') for key in PANIC]
    cases += [(SLEEPMON, key, bytes(4)) for key in TIMING]
    cases += [(path, 'status', b'disabled\0') for path in ('/', '/soc', ADSP, SLEEPMON)]
    cases += [
        (SLEEPMON, 'qcom,rproc-handle', bytes(4)),
        (SLEEPMON, 'qcom,rproc-handle', handle + bytes(4)),
        (ADSP, 'reg', struct.pack('>II', 0x03000000, 0x1000)),
        (ADSP, 'compatible', b'qcom,sun-cdsp-pas\0'),
        ('/soc/duplicate', 'compatible', BINDINGS[SLEEPMON] + b'\0'),
        ('/soc/duplicate', 'compatible', BINDINGS[ADSP] + b'\0'),
        ('/soc/duplicate', 'phandle', handle),
    ]
    for path, key, value in cases:
        trial = {**nodes, path: {**nodes.get(path, {}), key: value}}
        try:
            check_sleepmon(trial)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid {path} {key}')
    return len(cases)
