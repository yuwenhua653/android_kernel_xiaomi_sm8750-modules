# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the Annibale mi_cam production code with host AMU and timer fixtures."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


def function(source, name):
    start = re.search(r'^static [\w ]+\b' + name + r'\(', source, re.M)
    if not start:
        raise ValueError(name)
    return source[start.start():source.index('\n}', start.end()) + 2]


class MiCamTests(unittest.TestCase):
    def test_hal_control_amu_and_cleanup(self):
        here = Path(__file__).resolve().parent
        directory = here.parents[1] / 'qcom/opensource/camera-kernel/drivers/mi_cam'
        src = (directory / 'mi_cam.c').read_text()
        header = (directory / 'mi_cam.h').read_text()
        commands = '\n'.join(line for line in header.splitlines() if line.startswith('#define MI_CAM_')
                             or line.startswith('#define MICAM_WATCHDOG')
                             or line.startswith('#define CAM_CPUBG_DEFAULT'))
        layout = re.search(r'struct micam_amu_data \{[^}]+\};', header).group(0)
        state = re.search(r'struct micam_cpu_state \{[^}]+\};', src).group(0)
        names = ('micam_sample', 'micam_scale_cycles', 'micam_calibrate_cpu_cycles', 'micam_expire',
                 'cam_memstall_max_pct_store', 'cam_memstall_mult_store', 'micam_ioctl',
                 'micam_open', 'mi_camera_init', 'mi_cam_exit')
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            (temp / 'micam_layout.inc').write_text(commands + '\n' + layout + '\n' + state)
            (temp / 'micam_under_test.inc').write_text('\n'.join(function(src, n) for n in names))
            binary = temp / 'micam'
            subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra',
                            '-Werror', '-Wno-unused-parameter', '-fsanitize=undefined',
                            '-fno-sanitize-recover=all', '-I', str(temp), str(here / 'micam_runtime.c'),
                            '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
