# SPDX-License-Identifier: GPL-2.0-only
"""Compile the six production scheduling sources with a host fault-injection harness."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / 'xiaomi/scheduling/annibale'


class SchedulingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        names = ('annibale_sched.h', 'mi_schedule.c', 'metis.c', 'miloadtrace.c',
                 'migt.c', 'binder_prio.c', 'perf_helper.c')
        body = '\n'.join(line for name in names for line in (SOURCE / name).read_text().splitlines()
                         if not line.startswith('#include'))
        test = (HERE / 'annibale_aosp_sched_fixture.c').read_text()
        src = Path(tmp.name) / 'test.c'
        src.write_text(test.replace('/* INSERT PRODUCTION */', body))
        cls.exe = Path(tmp.name) / 'test'
        flags = ['-std=gnu11', '-Wall', '-Werror', '-Wno-unused-function', '-Wno-unused-variable',
                 '-Wno-unused-const-variable']
        if os.getenv('ANNIBALE_HOST_SANITIZE') == '1':
            flags += ['-no-pie', '-fsanitize=address,undefined', '-fno-sanitize-recover=all']
        subprocess.run([os.environ.get('CC', 'cc'), *flags, src, '-o', cls.exe], check=True)

    def run_case(self, name):
        subprocess.run([self.exe, name], check=True)

    def test_uid_accounting_epoch_and_unwind(self):
        self.run_case('uid')

    def test_inflight_uid_reselection_cannot_boost_next_window(self):
        self.run_case('epoch')

    def test_window_limits_and_accounting_wrap(self):
        self.run_case('load')

    def test_deadlines_and_frequency_vote_expiry(self):
        self.run_case('frame')

    def test_frequency_rollback_and_disable(self):
        self.run_case('qos')

    def test_binder_registration_failure_and_rollback(self):
        self.run_case('hooks')

    def test_binder_transaction_scope_and_default(self):
        self.run_case('priority')

    def test_log_validation_order_and_saturation(self):
        self.run_case('logs')

    def test_proc_setup_rollback_and_pid_filters(self):
        self.run_case('services')

    def test_long_wait_and_runqueue_accounting(self):
        self.run_case('timing')
