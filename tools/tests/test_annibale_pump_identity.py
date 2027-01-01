# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic log records only. No ADB, live hardware or proprietary inputs."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from annibale_pump_identity import classify


STOCK_SC = '[cp_sc8581]cp_charge_detect_device:2394 [0] sucess read device id = 85'
STOCK_SY = '[cp_sc8581]sc8581_probe:2499 [0] start sy6541 probe'
SC_PROBED = '[cp_sc8581]sc8581_probe:2546 [0] probe success 0'
SY_PROBED = '[cp_sy6541]sy6541_probe:1914 [0] probe success 0'
SC_VENDOR = '[cp_sc8581]ops_cp_get_chip_vendor:1820 [0] 3'
SY_VENDOR = '[cp_sy6541]ops_cp_get_chip_vendor:1336 [0] 5'
OSS_SC = '[cp_sc8581]ops_cp_get_chip_vendor:1860 [0] 3'
OSS_SY = '[cp_sc8581]cp_charge_detect_device:1794 [0] detected SY6541, requires its own driver'


class PumpIdentityTests(unittest.TestCase):
    def test_only_reviewed_master_records_identify(self):
        for line in (STOCK_SC, SC_VENDOR, OSS_SC, STOCK_SY, SY_PROBED, SY_VENDOR, OSS_SY):
            with self.subTest(line=line):
                result = classify(['<6>[   42.687653][  T253] [01:12:34:567-I]' + line + '\r\n'])
                self.assertEqual(result['status'], 'identified_in_log')
                self.assertEqual(result['pump_model'],
                                 'SC8585' if line in (STOCK_SC, SC_VENDOR, OSS_SC) else 'SY6541')
                self.assertFalse(result['charging_qualified'])
                self.assertFalse(result['device_identity_verified'])
                self.assertEqual(classify([line.replace('[0]', '[1]')])['status'], 'unknown')

    def test_r80_master_records_and_mixed_builds(self):
        sc = OSS_SC.replace('1860', '1861')
        sy = OSS_SY.replace('1794', '1795')
        family = SC_PROBED.replace('2546', '2734')
        unknown = '[cp_sc8581]cp_charge_detect_device:1799 [0] unknown charge pump ID 0xff'
        self.assertEqual(classify([sc, family])['pump_model'], 'SC8585')
        self.assertEqual(classify([sy])['pump_model'], 'SY6541')
        self.assertEqual(classify([family])['pump_model'], 'unknown')
        for pair in ((sc, sy), (sc, unknown), (sc, OSS_SC), (sy, family), (sy, OSS_SY)):
            with self.subTest(pair=pair):
                self.assertEqual(classify(pair)['status'], 'conflicting')
        for line in (sy, sc):
            self.assertEqual(classify([line.replace('[0]', '[1]')])['pump_model'], 'unknown')

    def test_aliases_probe_success_or_failed_reads_are_not_identity(self):
        lines = ['sc8585_master@6e', '4-006e', 'sc8581_charger_pump', 'sc8581_sy6541.ko',
                 'chip=SC8585 enable_bit=1', 'subpmic: cp type: 3', SC_PROBED,
                 '[cp_sc8581]sc8581_probe:2631 [0] probe success 0',
                 '[cp_sc8581]cp_charge_detect_device:2394 [0] failed to read device id, retry count = 5']
        self.assertEqual(classify([])['status'], 'unknown')
        for line in lines:
            self.assertEqual(classify([line])['pump_model'], 'unknown')

    def test_sc_ids_are_hex_and_only_85_identifies_sc8585(self):
        for device_id in range(256):
            message = STOCK_SC[:-2] + format(device_id, 'x')
            self.assertEqual(classify([message])['pump_model'], 'SC8585' if device_id == 0x85 else 'unknown')

    def test_malformed_wrong_profile_and_partial_lines_ignored(self):
        for line in (STOCK_SC + '0', STOCK_SC.replace('85', '0x85'), STOCK_SC[:-1],
                     STOCK_SC.replace(':2394', ':1'), 'Quoted: ' + STOCK_SC, STOCK_SC + ' ' + STOCK_SY,
                     SY_PROBED[:-1] + '1', OSS_SY[:-4], OSS_SC + '\x00', SY_VENDOR[:-1] + '3'):
            with self.subTest(line=line):
                self.assertEqual(classify([line])['status'], 'unknown')

    def test_denied_oss_binding_is_distinct_from_success(self):
        result = classify([OSS_SY, OSS_SY])
        self.assertEqual(result['master_evidence_counts'], {'sy_declined': 2})
        self.assertFalse(result['charging_qualified'])
        result = classify([STOCK_SY, SY_PROBED, SY_VENDOR])
        self.assertEqual(result['master_evidence_counts'], {'sy_dispatch': 1, 'sy_probe': 1, 'sy_vendor': 1})
        self.assertEqual(result['pump_model'], 'SY6541')

    def test_mixed_evidence_is_never_resolved_by_majority(self):
        for lines in ([STOCK_SC] * 10 + [STOCK_SY], [SC_PROBED, SY_VENDOR], [OSS_SC, OSS_SY],
                      [STOCK_SC, OSS_SC], [STOCK_SC, STOCK_SC[:-2] + '81'],
                      [OSS_SC, '[cp_sc8581]cp_charge_detect_device:1798 [0] unknown charge pump ID 0xff']):
            result = classify(lines)
            self.assertEqual(result['status'], 'conflicting')
            self.assertEqual(result['pump_model'], 'unknown')

    def test_cli_outputs_only_fixed_fields(self):
        for extra, status in (('', 1), (STOCK_SC, 0), (STOCK_SC + '\n' + STOCK_SY, 1)):
            data = b'\xffPrivate name\n' + extra.encode() + b'\nPersonal serial\n'
            run = subprocess.run([sys.executable, '-B', str(TOOLS / 'annibale_pump_identity.py')],
                                 input=data, capture_output=True)
            self.assertEqual(run.returncode, status)
            self.assertFalse(run.stderr)
            self.assertEqual(json.loads(run.stdout), classify(extra.splitlines()))
            for content in (b'Private', b'Personal', b'cp_sc8581', b'cp_charge_detect_device'):
                self.assertNotIn(content, run.stdout)


if __name__ == '__main__':
    unittest.main()
