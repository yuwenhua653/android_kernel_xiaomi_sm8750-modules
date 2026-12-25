# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks for candidates outside the normal Annibale load lists."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from annibale_services import FAN_GROUP, verify_fan


class CandidateChecks(unittest.TestCase):
    def test_perfmgr_policy(self):
        source = ROOT / 'xiaomi/perfmgr/annibale/tests/perf_policy_test.c'
        flags = ['-std=gnu11', '-O2', '-Wall', '-Werror']
        if os.environ.get('ANNIBALE_HOST_SANITIZE') == '1':
            flags += ['-fsanitize=undefined', '-fno-sanitize-recover=all']
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'policy'
            subprocess.run(['gcc', *flags, source, '-o', exe], check=True)
            subprocess.run([exe], check=True, timeout=15)

    @patch('annibale_services.module_info')
    def test_fan_provider_and_alias(self, info):
        stage = Path('/stage')
        path = stage / FAN_GROUP / 'mca_pwm_fan.ko'
        names = {'mca_log', 'mca_hwid', 'mca_sysfs', 'mca_parse_dts', 'mca_event'}
        item = {'path': str(path), 'depends': names}
        modules = {'mca_pwm_fan': item}
        info.return_value = ({'alias': ['of:N*T*Cxm,xm-pwm-fan']}, {})
        verify_fan(stage, modules)
        for missing in names:
            item['depends'] = names - {missing}
            with self.assertRaisesRegex(ValueError, 'missing ELF dependency'):
                verify_fan(stage, modules)
        item['depends'] = names
        info.return_value = ({'alias': ['of:N*T*Cother,fan']}, {})
        with self.assertRaisesRegex(ValueError, 'incompatible device alias'):
            verify_fan(stage, modules)
        with self.assertRaisesRegex(ValueError, 'missing review-only'):
            verify_fan(stage, {})
