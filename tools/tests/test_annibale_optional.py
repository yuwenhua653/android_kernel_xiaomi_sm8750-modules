# SPDX-License-Identifier: GPL-2.0-only
"""Host checks on the same sources that enter the ARM64 build."""
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import annibale_services as services
import qualify_annibale_mitee as probe
SRC = HERE.parents[1] / 'xiaomi/optional/annibale'
OBS = SRC / 'observers'


class Optional(unittest.TestCase):
    def test_isolation(self):
        names = [n for group in services.CANDIDATES.values() for n in group]
        self.assertEqual(len(names), 28)
        self.assertEqual(len(set(names)), len(names))
        self.assertLessEqual(set(names), services.SERVICE_IMPORTS.keys())
        reserved = set(names) | {'mitee_dlkm'}
        self.assertLessEqual(reserved, services.BUILD_ONLY)
        self.assertFalse(reserved.intersection(services.EARLY_SERVICES +
                                               services.LATE_SERVICES + tuple(services.OS4_SERVICES)))
        self.assertNotIn('mitee_dlkm', [n for g in services.SERVICE_GROUPS.values() for n in g])

    def test_trusted_signature(self):
        pairs = {'s%d' % i: i for i in range(187)}
        digest = hashlib.sha256(json.dumps(pairs, sort_keys=True).encode()).hexdigest()
        with patch.object(probe, 'PAIR_SHA256', digest):
            self.assertEqual(probe.check_pinned_pairs(pairs)['matching_imports'], 187)
            actual = dict(pairs, __sw_hweight32=1)
            self.assertEqual(probe.check_pinned_pairs(actual)['additional_imports'], ['__sw_hweight32'])
            for bad in (dict(actual, s10=3), dict(actual, extra=1),
                        {s: v for s, v in pairs.items() if v}):
                with self.assertRaisesRegex(ValueError, 'digest'):
                    probe.check_pinned_pairs(bad)

    def test_observer_algorithms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for src in (OBS / 'matt.c', OBS / 'matt.h', OBS / 'node_cache.c'):
                for path in re.findall(r'^#include <((?:linux|trace)/[a-z0-9_/.+-]+)>', src.read_text(), re.M):
                    self.assertNotIn('..', path)
                    header = root / path
                    header.parent.mkdir(exist_ok=True, parents=True)
                    header.touch()
            flags = ['-std=gnu11', '-Wall', '-Werror', '-O2', '-I', tmp, '-I', OBS]
            if os.environ.get('ANNIBALE_HOST_SANITIZE') == '1':
                flags.extend(['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie'])
            for kind in ('sampling', 'node'):
                with self.subTest(kind=kind):
                    exe = root / kind
                    subprocess.run([os.environ.get('CC', 'gcc'), *flags,
                                    HERE / f'annibale_{kind}_fixture.c', '-o', exe], check=True)
                    subprocess.run([exe], check=True)

    def test_protocol_registration_rollback(self):
        data = (SRC / 'ftun/ftun_main.c').read_text().split('static int __init tls_register')[1]
        self.assertRegex(data, r'err = tcp_register_ulp\([^;]+;\s+if \(!err\)\s+return 0;'
                              r'\s+tls_device_cleanup\(\);\s+err_strp:\s+tls_strp_dev_exit\(\);'
                              r'\s+err_pernet:\s+unregister_pernet_subsys')
        tango = (SRC / 'tango/tango32.c').read_text()
        self.assertIn('.mode = 0600', tango)
        self.assertLess(tango.index('security_file_ioctl_compat('), tango.index('->compat_ioctl('))
