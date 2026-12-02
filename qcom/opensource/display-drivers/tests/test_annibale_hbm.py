# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the production P11 DT parser and normal-backlight notification."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest


class HbmTest(unittest.TestCase):
    def test_panel_selection_and_request_edges(self):
        driver = Path(__file__).resolve().parents[1]
        selected = []
        for path, name in (("msm/dsi/dsi_panel.c", "dsi_panel_parse_annibale_hbm"),
                           ("msm/sde/sde_connector.c", "sde_connector_notify_annibale_hbm")):
            source = (driver / path).read_text(encoding="utf-8")
            start = source.index("static void " + name + "(")
            end = source.index("\n}", start) + 2
            selected.append(source[start:end])

        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            (directory / "display_hbm_under_test.inc").write_text("\n".join(selected))
            fixture = Path(__file__).with_name("annibale_hbm.c")
            if os.name == "nt":
                executable = directory / "display_hbm.exe"
                args = ["cl", "/nologo", "/std:c11", "/W4", "/WX", "/RTC1",
                        "/I" + str(directory), str(fixture), "/Fe:" + str(executable)]
            else:
                executable = directory / "display_hbm"
                args = [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-I", str(directory), str(fixture),
                        "-o", str(executable)]
            subprocess.run(args, cwd=directory, check=True)
            subprocess.run([str(executable)], check=True)


if __name__ == "__main__":
    unittest.main()
