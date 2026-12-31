# SPDX-License-Identifier: GPL-2.0-only
"""Run the production mi_game control and tracepoint paths across thread barriers."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCES = HERE.parents[1] / 'xiaomi/os4/annibale'


class AnnibaleMiGame(unittest.TestCase):
    def test_window_lifetime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('trace/events/sched.h', 'linux/module.h', 'linux/notifier.h',
                         'linux/sched/task.h', 'linux/uaccess.h'):
                header = root / name
                header.parent.mkdir(parents=True, exist_ok=True)
                header.touch()
            exe = root / 'mi_game'
            flags = ['-std=gnu11', '-pthread', '-Wall', '-Werror', '-O1', '-I', tmp,
                     '-I', str(SOURCES)]
            if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
                flags += ['-fno-pie', '-no-pie', '-fsanitize=address,undefined',
                          '-fno-sanitize-recover=all']
            subprocess.run(['gcc', *flags, str(HERE / 'annibale_mi_game_fixture.c'),
                            '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
