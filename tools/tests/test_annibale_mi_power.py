# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the real mi_power class, PM notifier and error unwinding on the host."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


class MiPowerTests(unittest.TestCase):
    def test_faults_and_snapshots(self):
        tests = Path(__file__).resolve().parent
        path = tests.parents[1] / 'xiaomi/power/annibale'
        src = (path / 'mi_power.h').read_text() + (path / 'mi_power.c').read_text()
        src = re.sub(r'^#include[^\n]*\n', '', src, flags=re.MULTILINE)
        fixture = (tests / 'annibale_mi_power_fixture.c').read_text()
        with tempfile.TemporaryDirectory(prefix='annibale-mi-power-') as td:
            srcpath, exe = Path(td) / 'test.c', Path(td) / 'mi-power-test'
            srcpath.write_text(fixture.replace('/* PRODUCTION */', src))
            flags = ['-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                     '-Wno-sign-compare', '-fsanitize=undefined', '-fno-sanitize-recover=all']
            if os.environ.get('MI_POWER_TEST_ASAN') == '1':
                flags.extend(['-fsanitize=address', '-no-pie'])
            subprocess.run([os.environ.get('CC', 'cc'), *flags, srcpath, '-o', exe], check=True)
            subprocess.run([exe], check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
