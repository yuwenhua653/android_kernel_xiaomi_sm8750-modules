# SPDX-License-Identifier: GPL-2.0-only
"""Reject a valid-looking DT with the wrong controller, banks, channels or IRQ."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annibale_peripherals as hw
from prepare_annibale_oss_policy import check_board_alias, PROFILE


def available(nodes, path):
    return path in nodes and nodes[path].get('status', b'okay\0') == b'okay\0'


class PeripheralChecks(unittest.TestCase):
    def setUp(self):
        u = hw.u32
        st = hw.strings
        self.nodes = {
            path: {'compatible': st(compatible)} for path, compatible in [
                (hw.USB, 'qcom,usb-audio-qmi-dev'), (hw.SMMU, 'qcom,qsmmu-v500'),
                (hw.ADC, 'qcom,glink-adc'), (hw.ADC.rsplit('/', 1)[0], 'qcom,qti-pmic-glink'),
                (hw.PWM, 'qcom,pmk8550-pwm'), (hw.LP, 'qcom,pm8350c-pwm'),
                (hw.ECM, 'qcom,amoled-ecm'), (hw.RNG, 'qcom,trng'),
                (hw.HDMI, 'qcom,msm-ext-disp-audio-codec-rx'),
                (hw.HDMI.rsplit('/', 1)[0], 'qcom,msm-ext-disp')]}
        n = self.nodes
        n[hw.SMMU].update({'#iommu-cells': u(2), 'phandle': u(1)})
        n[hw.USB].update({'iommus': u(1, 0x100b, 0), 'qcom,iommu-dma': st('disabled'),
                          'qcom,usb-audio-stream-id': u(11), 'qcom,usb-audio-intr-num': u(2)})
        n[hw.RNG]['reg'] = u(0x10c3000, 4096)
        n[hw.ADC]['#io-channel-cells'] = u(1)
        for i, chan in enumerate([0x1066801, 0x1066802, 0x1066803, 0x1066901, 0x1066902, 0x1066903]):
            n[hw.ADC + '/' + str(i)] = {'reg': u(chan)}
        for idx, addr in enumerate([0x7c00, 0x7d00, 0x9800, 0x8400, 0x8500], 2):
            n[hw.PMK + f'/sdam@{addr:x}'] = {
                'compatible': st('qcom,spmi-sdam'), 'reg': u(addr), 'phandle': u(idx)}
        n[hw.ECM].update({'reg': u(0xf900), 'interrupts': u(0, 124, 1, 1, 0, 125, 1, 1, 0, 152, 1, 1),
                          'interrupt-names': st('ecm-sdam0', 'ecm-sdam1', 'ecm-sdam2'),
                          'nvmem': u(2, 3, 4), 'nvmem-names': st('amoled-ecm-sdam0',
                                                                 'amoled-ecm-sdam1', 'amoled-ecm-sdam2')})
        n[hw.PWM]['#pwm-cells'] = u(2)
        n[hw.LP].update({'nvmem': u(5, 6), '#pwm-cells': u(2),
                         'nvmem-names': st('lpg_chan_sdam', 'lut_sdam')})

    def test_contract_and_mutations(self):
        positive = hw.check_peripherals(self.nodes, available)
        self.assertEqual(positive['glink_adc_channels'], 6)
        self.assertEqual(hw.negative_checks(self.nodes, available), 16)
        self.assertEqual(hw.check_peripherals(self.nodes, available), positive)

    def test_duplicate_selector_or_supplier(self):
        self.nodes[hw.ADC + '/duplicate'] = self.nodes[hw.ADC + '/0']
        with self.assertRaisesRegex(ValueError, 'selectors'):
            hw.check_peripherals(self.nodes, available)
        del self.nodes[hw.ADC + '/duplicate']
        self.nodes['/other'] = {'phandle': hw.u32(4)}
        with self.assertRaisesRegex(ValueError, 'phandle'):
            hw.check_peripherals(self.nodes, available)

    def test_both_pwm_aliases_required(self):
        aliases = ['of:N*T*Cqcom,pm8350c-pwm', 'of:N*T*Cqcom,pmk8550-pwm']
        for alias in aliases:
            with self.assertRaises(ValueError):
                check_board_alias({'oss_profile': PROFILE}, 'leds_qcom_lpg', [alias])
        self.assertIn(check_board_alias({'oss_profile': PROFILE}, 'leds_qcom_lpg', aliases), aliases)

    def test_providers(self):
        cfg = [f'CONFIG_{k}=m' for k in hw.CONFIG] + [f'CONFIG_{k}=y' for k in hw.BUILTIN]
        mods = {k: {'path': k + '.ko'} for k in hw.IMPORTS}
        plan = {'partitions': {'vendor_dlkm': list(mods)}}
        verified = {'modules': mods}
        for i in range(len(cfg)):
            with self.assertRaisesRegex(ValueError, 'configuration'):
                hw.check_peripheral_plan('\n'.join(cfg[:i] + cfg[i+1:]), plan, verified)

        def read(path):
            return {'name': [path.stem], 'alias': ['of:N*T*Cqti-regulator-fixed']}, dict.fromkeys(hw.IMPORTS[path.stem])

        with patch.object(hw, 'module_info', read), patch.object(hw, 'sections') as sec:
            sec.return_value = {'.rodata': b'qcom,amoled-ecm\0qti-reg-fixed-voltage\0'}
            hw.check_peripheral_plan('\n'.join(cfg), plan, verified)
            plan['partitions']['vendor_boot'] = ['qti_fixed_regulator']
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                hw.check_peripheral_plan('\n'.join(cfg), plan, verified)
            plan['partitions']['vendor_boot'] = ['fixed']
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                hw.check_peripheral_plan('\n'.join(cfg), plan, verified)
            plan['partitions']['vendor_boot'] = []
            sec.return_value = {'.rodata': b'qcom,amoled-ecm\0reg-fixed-voltage\0'}
            with self.assertRaisesRegex(ValueError, 'wrong QTI'):
                hw.check_peripheral_plan('\n'.join(cfg), plan, verified)
            sec.return_value = {'.rodata': b'qcom,amoled-ecmX\0qti-reg-fixed-voltage\0'}
            with self.assertRaisesRegex(ValueError, 'unlinked'):
                hw.check_peripheral_plan('\n'.join(cfg), plan, verified)
