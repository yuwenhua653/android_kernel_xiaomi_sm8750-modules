# SPDX-License-Identifier: GPL-2.0-only
"""Qualify the USB audio, display, TRNG and PMIC suppliers selected for Sun."""
import struct
from pathlib import Path

from verify_annibale_modules import module_info, sections

USB = '/soc/usb_audio_qmi_dev'
SMMU = '/soc/apps-smmu@15000000'
ADC = '/soc/qcom,pmic_glink_log/qcom,glink-adc'
SPMI = '/soc/qcom,spmi@c42d000'
PMK = SPMI + '/qcom,pmk8550@0'
ECM = SPMI + '/qcom,pmd802x@4/amoled-ecm@f900'
LP = SPMI + '/qcom,pm8550@1/led-controller'
PWM = PMK + '/pmk8550-pwm'
RNG = '/soc/rng@10c3000'
HDMI = '/soc/qcom,msm-ext-disp/qcom,msm-ext-disp-audio-codec-rx'

CONFIG = ('REGULATOR_QTI_FIXED_VOLTAGE', 'REGULATOR_PROXY_CONSUMER', 'REGULATOR_DEBUG_CONTROL',
          'USB_XHCI_SIDEBAND', 'SND_USB_AUDIO_QMI', 'QTI_GLINK_ADC', 'HWMON',
          'SENSORS_QTI_AMOLED_ECM', 'NVMEM_SPMI_SDAM', 'LEDS_QCOM_LPG',
          'CRYPTO_DEV_QCOM_RNG', 'QTI_PMIC_GLINK', 'QCOM_SMP2P_SLEEPSTATE', 'QSEE_IPC_IRQ_BRIDGE')
BUILTIN = ('SND_USB_AUDIO', 'USB_XHCI_HCD', 'USB_XHCI_PLATFORM', 'REGULATOR_FIXED_VOLTAGE')
IMPORTS = {
    'qti_fixed_regulator': ('devm_regulator_proxy_consumer_register', 'devm_regulator_debug_register',
                            'regulator_proxy_consumer_sync_state', 'devm_regulator_register'),
    'smp2p_sleepstate': ('devm_qcom_smem_state_get', 'devm_request_threaded_irq',
                         'unregister_pm_notifier'),
    'qsee_ipc_irq_bridge': ('free_irq', 'cdev_device_add', 'cdev_device_del',
                            'qcom_unregister_ssr_notifier', 'of_irq_get'),
    'xhci_sideband': ('xhci_create_secondary_interrupter', 'xhci_remove_secondary_interrupter'),
    'snd_usb_audio_qmi': ('snd_usb_register_platform_ops', 'snd_usb_unregister_platform_ops',
                          'xhci_sideband_remove_endpoint', 'xhci_sideband_remove_interrupter'),
    'qti_glink_adc': ('pmic_glink_register_client', 'pmic_glink_unregister_client', 'pmic_glink_write'),
    'hwmon': ('device_register',),
    'qti_amoled_ecm': ('devm_nvmem_device_get', 'devm_hwmon_device_register_with_groups'),
    'leds_qcom_lpg': ('pwmchip_add', 'pwmchip_remove', 'devm_nvmem_device_get'),
    'qcom_rng': ('crypto_register_rng',),
    'hdmi_dlkm': ('msm_ext_disp_register_audio_codec', 'msm_ext_disp_select_audio_codec'),
}


def check_peripheral_plan(config, plan, verified):
    lines = config.splitlines()
    for symbol in CONFIG + BUILTIN:
        expected = 'CONFIG_' + symbol + '='
        if [v for v in lines if v.startswith(expected)] != [expected + ('m' if symbol in CONFIG else 'y')]:
            raise ValueError('unexpected peripheral configuration: ' + symbol)
    for name, interfaces in IMPORTS.items():
        if plan['partitions']['vendor_dlkm'].count(name) != 1:
            raise ValueError('missing late peripheral ' + name)
        path = Path(verified['modules'][name]['path'])
        info, imported = module_info(path)
        if info['name'] != [name] or not set(interfaces) <= imported.keys():
            raise ValueError('peripheral provider mismatch: ' + name)
        if name == 'qti_fixed_regulator':
            # fixed.c is compiled twice. Only the QTI build provides the
            # distinct platform driver and the AVDD proxy operations.
            data = sections(path)
            if ('of:N*T*Cqti-regulator-fixed' not in info.get('alias', []) or
                    not any(b'qti-reg-fixed-voltage\0' in v for k, v in data.items()
                            if k.startswith('.rodata'))):
                raise ValueError('wrong QTI regulator driver')
        if name == 'qti_amoled_ecm':
            # This platform driver does not publish MODULE_DEVICE_TABLE.
            if b'qcom,amoled-ecm' not in sections(path).get('.rodata', b'').split(b'\0'):
                raise ValueError('unlinked AMOLED-ECM match table')
    selected = [n for group in plan['partitions'].values() for n in group]
    if selected.count('qti_fixed_regulator') != 1 or 'fixed' in selected:
        raise ValueError('duplicate regulator-fixed provider')


def u32(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def strings(*values):
    return b''.join(s.encode() + b'\0' for s in values)


def check_peripherals(nodes, active):
    def match(path, compatible):
        if (path not in nodes or not active(nodes, path) or
                compatible.encode() not in nodes[path].get('compatible', b'').split(b'\0')):
            raise ValueError('missing peripheral: ' + path)

    def verify(path, key, expected):
        if nodes.get(path, {}).get(key) != expected:
            raise ValueError(f'{path}: incorrect {key}')

    def ref(path):
        value = nodes[path].get('phandle', b'')
        if len(value) != 4 or value in (u32(0), u32(0xffffffff)) or sum(
                props.get('phandle') == value for props in nodes.values()) != 1:
            raise ValueError('invalid supplier phandle: ' + path)
        return value

    match(USB, 'qcom,usb-audio-qmi-dev')
    match(SMMU, 'qcom,qsmmu-v500')
    verify(SMMU, '#iommu-cells', u32(2))
    verify(USB, 'iommus', ref(SMMU) + u32(0x100b, 0))
    verify(USB, 'qcom,usb-audio-stream-id', u32(11))
    verify(USB, 'qcom,usb-audio-intr-num', u32(2))
    # The USB offload driver allocates and attaches the domain itself.
    verify(USB, 'qcom,iommu-dma', strings('disabled'))
    match(HDMI, 'qcom,msm-ext-disp-audio-codec-rx')
    match(HDMI.rsplit('/', 1)[0], 'qcom,msm-ext-disp')
    match(ADC, 'qcom,glink-adc')
    match(ADC.rsplit('/', 1)[0], 'qcom,qti-pmic-glink')
    verify(ADC, '#io-channel-cells', u32(1))
    channels = sorted(props.get('reg', b'') for path, props in nodes.items()
                      if path.rsplit('/', 1)[0] == ADC and active(nodes, path))
    if channels != [u32(base + i) for base in (0x01066800, 0x01066900) for i in range(1, 4)]:
        raise ValueError('unexpected GLINK ADC channel selectors')
    match(RNG, 'qcom,trng')
    verify(RNG, 'reg', u32(0x10c3000, 0x1000))
    match(ECM, 'qcom,amoled-ecm')
    verify(ECM, 'reg', u32(0xf900))
    verify(ECM, 'interrupt-names', strings(*(f'ecm-sdam{i}' for i in range(3))))
    verify(ECM, 'interrupts', b''.join(u32(0, i, 1, 1) for i in (0x7c, 0x7d, 0x98)))
    match(PWM, 'qcom,pmk8550-pwm')
    match(LP, 'qcom,pm8350c-pwm')
    for path in (LP, PWM):
        verify(path, '#pwm-cells', u32(2))
    for path, addresses, names in (
            (ECM, (0x7c00, 0x7d00, 0x9800), tuple(f'amoled-ecm-sdam{i}' for i in range(3))),
            (LP, (0x8400, 0x8500), ('lpg_chan_sdam', 'lut_sdam'))):
        expected = b''
        for addr in addresses:
            bank = PMK + f'/sdam@{addr:x}'
            match(bank, 'qcom,spmi-sdam')
            verify(bank, 'reg', u32(addr))
            expected += ref(bank)
        verify(path, 'nvmem', expected)
        verify(path, 'nvmem-names', strings(*names))
    return {'usb_audio_stream': 11, 'usb_audio_irq': 2, 'glink_adc_channels': len(channels),
            'ecm_banks': 3, 'pwm_providers': 2, 'lpg_banks': 2, 'external_audio_rx': 1, 'trng': 1}


def negative_checks(nodes, active):
    # Apply each mutation to a shallow copy only.
    cases = (
        (SMMU, 'status', strings('disabled')), (SMMU, '#iommu-cells', u32(1)),
        (USB, 'iommus', u32(0, 0x100b, 0)), (USB, 'qcom,usb-audio-stream-id', u32(10)),
        (USB, 'qcom,usb-audio-intr-num', u32(0)), (USB, 'qcom,iommu-dma', strings('bypass')),
        (ADC, '#io-channel-cells', u32(0)), (ADC.rsplit('/', 1)[0], 'status', strings('disabled')),
        (ECM, 'interrupt-names', strings('ecm-sdam0')), (ECM, 'interrupts', u32(0, 1, 1, 1)),
        (ECM, 'nvmem', nodes[LP]['nvmem']), (PMK + '/sdam@7c00', 'reg', u32(0x9800)),
        (LP, 'nvmem-names', strings('lut_sdam', 'lpg_chan_sdam')),
        (PWM, '#pwm-cells', u32(1)), (RNG, 'reg', u32(0x10c3000, 0)),
        (HDMI, 'status', strings('disabled')),
    )
    for path, key, value in cases:
        changed = {**nodes, path: {**nodes[path], key: value}}
        try:
            check_peripherals(changed, active)
        except ValueError:
            continue
        raise ValueError(f'accepted bad {key} on {path}')
    return len(cases)
