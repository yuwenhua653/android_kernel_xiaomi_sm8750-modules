import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

from test_verify_annibale_modules import elf_module

sys.path.insert(0, str(Path(__file__).parents[1]))
spec = importlib.util.spec_from_file_location(
    "coverage_check", Path(__file__).parents[1] / "check_annibale_oss_coverage.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CoverageTests(unittest.TestCase):
    def test_variants_and_renamed_implementation_are_not_silently_waived(self):
        with tempfile.TemporaryDirectory() as td:
            source = {"modules": {}}
            for name in ["same", "replacement"]:
                path = Path(td) / (name + ".ko")
                elf_module(path, name)
                source["modules"][name] = {
                    "path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            result = module.coverage({"modules": [{"name": name} for name in
                ["same", "same", "original", "optional"]]}, source)
            self.assertEqual(result["stock_unique_names"], 3)
            self.assertEqual(result["same_name_covered"], ["same"])
            self.assertEqual(result["missing_same_name_source"], ["optional", "original"])
            self.assertFalse(result["module_name_coverage_complete"])

    def test_stale_or_missing_file_cannot_cover_a_module(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "source.ko"
            path.write_bytes(b"changed")
            source = {"modules": {"same": {"path": str(path), "sha256": "0" * 64},
                                  "absent": {"path": str(path) + ".absent", "sha256": "0" * 64}}}
            result = module.coverage({"modules": [{"name": "same"}, {"name": "absent"}]}, source)
            self.assertEqual(len(result["invalid_source_files"]), 2)
            self.assertEqual(result["same_name_covered"], [])

    def test_name_completion_never_certifies_flashing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "source.ko"
            elf_module(path, "same")
            result = module.coverage({"modules": [{"name": "same"}]}, {
                "modules": {"same": {"path": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}})
            self.assertTrue(result["module_name_coverage_complete"])
            self.assertFalse(result["flash_ready"])

    def test_correct_digest_cannot_hide_wrong_elf_name_release_or_architecture(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "source.ko"
            for name, release, arch, error in [
                    ("other", "6.6.test", 183, "identifies as other"),
                    ("same", "6.6.old", 183, "release differs"),
                    ("same", "6.6.test", 62, "expected ARM64")]:
                with self.subTest(name=name, release=release, arch=arch):
                    elf_module(path, name, release=release, machine=arch)
                    result = module.coverage({"modules": [{"name": "same"}]}, {
                        "release": "6.6.test", "modules": {"same": {"path": str(path),
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}})
                    self.assertFalse(result["module_name_coverage_complete"])
                    self.assertIn(error, result["invalid_source_files"][0]["error"])

    def test_empty_inventory_does_not_pass(self):
        result = module.coverage({"modules": []}, {"modules": {}})
        self.assertFalse(result["module_name_coverage_complete"])
        self.assertFalse(result["flash_ready"])


if __name__ == "__main__":
    unittest.main()
