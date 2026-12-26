#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Inspect observer metadata on one authorized USB Annibale without root.

Exit 0 requires consistent module, binding, power-directory and release
evidence. Exit 1 means no eligible target. Exit 2 means incomplete or
inconsistent observations. No counters, character devices or PM controls
are opened. A bound driver does not establish runtime functionality.
"""
import argparse
import json
from pathlib import Path
import posixpath
import re
import stat

from annibale_llcc import PERFMON
from annibale_sleepmon import SLEEPMON
from capture_annibale_boot_readiness import execute

# platform driver name, device name from of_device_make_bus_id(), DT path
OBSERVERS = {
    'adsp_sleepmon': ('adsp_sleepmon', 'soc:adsp-sleepmon', SLEEPMON),
    'llcc_perfmon': ('qcom_llcc_perfmon', '24800000.cache-controller:llcc_perfmon', PERFMON),
}
PLATFORM = '/sys/bus/platform'
DT_BASE = '/sys/firmware/devicetree/base'
PINS = Path(__file__).resolve().parents[1] / 'configs' / 'annibale-ci-pins.json'


def expected_release():
    """Compare against this checkout. Never print a phone's uname string."""
    try:
        commit = json.loads(PINS.read_bytes())['kernel']['commit']
    except (OSError, KeyError, TypeError, ValueError):
        return None
    if isinstance(commit, str) and re.fullmatch('[0-9a-f]{40}', commit):
        return '6.6.144-4k-g' + commit[:12]
    return None


def module_states(raw):
    """Discard names outside the allowlist, addresses, refcounts and taints."""
    states = {}
    for line in (raw or '').splitlines():
        fields = line.split()
        if not fields or fields[0] not in OBSERVERS:
            continue
        module = fields[0]
        if (module in states or len(fields) < 6 or not re.fullmatch('[1-9][0-9]*', fields[1])
                or fields[4] not in ('Live', 'Loading', 'Unloading')
                or not re.fullmatch('0x[0-9a-fA-F]+', fields[5])):
            states[module] = 'inconsistent'
        else:
            states[module] = fields[4].lower()
    return {name: states.get(name, 'unknown') for name in OBSERVERS}


def compare(value, expected):
    if value is None or expected is None:
        return 'unknown'
    return 'matched' if value == expected else 'mismatch'


def observer(read, name):
    driver, device, node = OBSERVERS[name]
    module = '/sys/module/' + name
    drv = PLATFORM + '/drivers/' + driver
    dev = PLATFORM + '/devices/' + device
    state = read('cat', module + '/initstate')
    state = state if state in ('live', 'going', 'coming') else 'unknown'

    def target(path, parent=None):
        # readlink -f may succeed on a missing final path. Require a real
        # symlink and resolve its relative target on the host instead.
        raw = read('readlink', path)
        if raw is None:
            return None
        base = parent or posixpath.dirname(path)
        return posixpath.normpath(posixpath.join(base, raw))

    registration = {
        'driver_module': compare(target(drv + '/module'), module),
        'module_driver': compare(target(module + '/drivers/platform:' + driver), drv),
    }
    # Confirm the same device from both sides. The directory in the
    # driver alone may appear during probe or disappear during removal.
    physical = target(dev)
    if physical is not None and not re.fullmatch(
            r'/sys/devices/platform/(?:[a-zA-Z0-9_.,:@-]+/)*' + re.escape(device), physical):
        member = 'mismatch'
    else:
        member = compare(target(drv + '/' + device), physical)
    binding = {
        'driver_device': member,
        'device_driver': compare(target(dev + '/driver', physical), drv) if physical else 'unknown',
        'of_node': compare(target(dev + '/of_node', physical), DT_BASE + node) if physical else 'unknown',
    }
    # Only look up the directory mode. Reading power attributes cannot
    # prove that suspend, resume or any PM notifier is working.
    mode = read('stat', '-c', '%f', dev + '/power')
    power = 'unknown'
    if mode and re.fullmatch('[0-9a-fA-F]{1,8}', mode):
        power = 'present' if stat.S_ISDIR(int(mode, 16)) else 'wrong_type'
    return {'initstate': state, 'registration': registration, 'binding': binding,
            'power_directory': power}


def classify(record):
    start, end = record['proc_start'], record['proc_end']
    init = record['initstate']
    links = list(record['registration'].values())
    device = list(record['binding'].values())
    if ('mismatch' in links + device or 'inconsistent' in (start, end)
            or (start != end and 'unknown' not in (start, end))):
        return 'inconsistent'
    if start == end == init == 'unknown' and set(links + device) == {'unknown'}:
        return 'unknown'
    if start != 'live' or end != 'live' or init != 'live' or set(links) != {'matched'}:
        return 'partial'
    if set(device) != {'matched'}:
        return 'registered'
    return 'bound'


def inspect(adb):
    # Select a USB transport without asking for any device identifiers.
    def read(*args):
        item = execute([adb, '-d', 'shell', *args])
        if item['status'] == 'ok' and not item.get('stderr'):
            return item['stdout'].strip() or None
        return None

    def check_target():
        vendor = read('getprop', 'ro.product.vendor.device')
        product = read('getprop', 'ro.product.device')
        if (vendor or product) != 'annibale':
            raise ValueError('One authorized USB Annibale is required.')

    check_target()
    release = read('uname', '-r')
    before = module_states(read('cat', '/proc/modules'))
    records = {name: observer(read, name) for name in OBSERVERS}
    after = module_states(read('cat', '/proc/modules'))
    final = read('uname', '-r')
    check_target()
    for name, record in records.items():
        record.update(proc_start=before[name], proc_end=after[name])
        record['evidence'] = classify(record)
    version = compare(release, expected_release())
    if not final or not release:
        version = 'unknown'
    elif final != release:
        version = 'changed'
    complete = version == 'matched' and all(
        row['evidence'] == 'bound' and row['power_directory'] == 'present'
        for row in records.values())
    return {'kernel_release': version, 'observers': records, 'metadata_complete': complete,
            'hardware_verified': False, 'pm_behavior_tested': False,
            'scope': 'Read-only metadata. Unknown fields may reflect access restrictions.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb', help='Path to adb')
    args = parser.parse_args()
    try:
        report = inspect(args.adb)
    except ValueError as error:
        parser.exit(1, str(error) + '\n')
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report['metadata_complete']:
        parser.exit(2, 'Metadata is incomplete or inconsistent. Review the report.\n')


if __name__ == '__main__':
    main()
