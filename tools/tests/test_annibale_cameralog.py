# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the K90 camera log source against an in-memory character device."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


class CameraLogTests(unittest.TestCase):
    def test_fifo_ioctl_and_registration_lifecycle(self):
        tests = Path(__file__).resolve().parent
        driver = tests.parents[1] / "qcom/opensource/camera-kernel/drivers/cam_log"
        src = (driver / "cam_log.h").read_text() + (driver / "cameralog.c").read_text()
        src = re.sub(r"^#include[^\n]*\n", "", src, flags=re.MULTILINE)
        fixture = (tests / "annibale_cameralog_fixture.c").read_text()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            path.joinpath("driver.inc").write_text(src)
            path.joinpath("test.c").write_text(fixture)
            exe = path / "cameralog-test"
            subprocess.run([os.environ.get("CC", "cc"), "-std=gnu11", "-pthread",
                            "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
                            "-fsanitize=undefined", str(path / "test.c"), "-o", str(exe)],
                           check=True)
            subprocess.run([str(exe)], check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
