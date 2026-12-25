# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the nine OS4 translation units with explicit kernel boundary fakes."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCES = HERE.parents[1] / 'xiaomi/os4/annibale'


class AnnibaleOS4Sched(unittest.TestCase):
    def test_controls_and_lifetime(self):
        # Only shadow target kernel headers. Production .c/.h bodies stay intact.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in (*SOURCES.glob('*.c'), *SOURCES.glob('*.h')):
                for name in re.findall(r'^#include <([\w/.-]+)>', source.read_text(), re.M):
                    if name.startswith(('linux/', 'trace/')) and '..' not in name:
                        header = root / name
                        header.parent.mkdir(parents=True, exist_ok=True)
                        header.touch()
            exe = root / 'os4'
            flags = ['-std=gnu11', '-Wall', '-Werror', '-O1', '-I', tmp, '-I', str(SOURCES)]
            if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fno-pie', '-no-pie', '-fsanitize=address,undefined',
                          '-fno-sanitize-recover=all']
            subprocess.run(['gcc', *flags, str(HERE / 'annibale_os4_sched_fixture.c'),
                            '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
