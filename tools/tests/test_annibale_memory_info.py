# SPDX-License-Identifier: GPL-2.0-only
"""Build the production read-only memory inventory against a fault-injected host."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'xiaomi/memory/annibale/mi_memory.c'


class MemoryInfoTests(unittest.TestCase):
    def test_inventory_and_lifetime(self):
        driver = re.sub(r'^#include .*$', '', SOURCE.read_text(), flags=re.MULTILINE)
        fixture = Path(__file__).with_name('annibale_memory_info.c').read_text()
        code = fixture.replace('/* DRIVER */', driver)
        flags = ['-std=gnu11', '-Wall', '-Werror', '-Wno-unused-function', '-O2']
        if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
            flags.extend(['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie'])
        with tempfile.TemporaryDirectory() as folder:
            exe = str(Path(folder) / 'check')
            subprocess.run([os.getenv('CC', 'gcc'), *flags, '-x', 'c', '-', '-o', exe],
                           input=code, text=True, check=True)
            subprocess.run([exe], check=True, timeout=15)

    def test_no_vendor_commands_or_private_layout(self):
        source = SOURCE.read_text()
        for token in ('scsi_execute', 'ufshcd_query_descriptor_retry', 'debugfs_create',
                      'scsi_alloc_request', 'shost_priv(', 'hba->priv', 'module_param(',
                      'UPIU_QUERY_OPCODE_WRITE', 'ufshcd_query_attr', 'register_chrdev'):
            self.assertNotIn(token, source)
        self.assertIn('ufshcd_read_desc_param(', source)
        self.assertIn('DEVICE_DESC_PARAM_SN', source)
        self.assertNotIn('DEVICE_ATTR_RW', source)
