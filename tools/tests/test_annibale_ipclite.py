# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the SUN IPCLite IRQ/teardown and initialization failure paths."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


def function(source, name):
    start = re.search(r'^(?:static )?(?:int|void) (?:__init |__exit )?' +
                      name + r'\(', source, re.MULTILINE)
    if not start:
        raise AssertionError(name)
    return source[start.start():source.index('\n}', start.start()) + 2]


class IpcliteTests(unittest.TestCase):
    def test_irq_drain_and_sysfs_rollback(self):
        here = Path(__file__).resolve().parent
        driver = here.parents[1] / 'qcom/opensource/synx-kernel/msm/synx'
        provider = (driver / 'ipclite.c').read_text()
        client = (driver / 'test/ipclite_test.c').read_text()
        bodies = [function(provider, name) for name in
                  ('ipclite_rx_test_data', 'ipclite_register_test_client_v0',
                   'ipclite_unregister_test_client')]
        bodies.extend(function(client, name) for name in
                      ('ipclite_test_sysfs_node_setup', 'ipclite_test_init',
                       'ipclite_test_exit'))
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / 'ipclite_under_test.inc').write_text('\n'.join(bodies))
            src = here / 'ipclite_runtime.c'
            if os.name == 'nt':
                binary = dest / 'test.exe'
                cmd = ['cl', '/nologo', '/std:c11', '/W3', '/WX', '/RTC1',
                       '/I' + tmp, str(src), '/Fe:' + str(binary)]
            else:
                binary = dest / 'test'
                cmd = ['cc', '-std=gnu11', '-Wall', '-Werror', '-pthread',
                       '-fsanitize=undefined', '-I', tmp, str(src), '-o', str(binary)]
            subprocess.run(cmd, cwd=tmp, check=True)
            subprocess.run([str(binary)], cwd=tmp, timeout=15, check=True)
