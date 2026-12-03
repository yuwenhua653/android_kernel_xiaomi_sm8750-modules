# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess
import tempfile
import unittest


class TypeCAudioTests(unittest.TestCase):
    def test_jack_lifetime_and_reports(self):
        tests = Path(__file__).resolve().parent
        codecs = tests.parents[1] / 'qcom/opensource/audio-kernel/asoc/codecs'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('linux/device.h', 'linux/module.h', 'linux/mutex.h',
                         'linux/notifier.h', 'linux/usb/ucsi_glink.h',
                         'sound/core.h', 'sound/jack.h', 'sound/soc.h'):
                header = root / name
                header.parent.mkdir(parents=True, exist_ok=True)
                header.touch()
            binary = root / 'typec-audio'
            subprocess.run(['cc', '-std=gnu11', '-Wall', '-Werror',
                            '-fsanitize=undefined', '-I', str(root), '-I', str(codecs),
                            str(tests / 'annibale_typec_audio_fixture.c'), '-o', str(binary)],
                           check=True)
            subprocess.run([str(binary)], check=True)
