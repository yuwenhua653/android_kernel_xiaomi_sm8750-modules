#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check Annibale GLINK character-device metadata without opening a port.

Run with one authorized Android device. A successful match confirms only
device numbering, never packet traffic, modem state or ROM compatibility.
No raw command output, device identifiers, messages or logs are retained.
"""
import argparse
import json
import re
import stat
from collections import Counter

from annibale_ipc import CHANNELS, GLINK_PKT, IPC_PROVIDERS
from capture_annibale_boot_readiness import choose_device, execute

MODULES = (*IPC_PROVIDERS[GLINK_PKT], GLINK_PKT, 'boot_stats', 'msm_show_epoch')


def numbers(raw, pattern, base):
    if raw is not None and re.fullmatch(pattern, raw):
        return tuple(int(x, base) for x in raw.split(':'))
    return None


def compare_node(device, sysfs):
    # stat emits raw mode and device components in hex. Sysfs uses decimal.
    node = numbers(device, r'[0-9a-fA-F]{1,8}(:[0-9a-fA-F]{1,8}){2}', 16)
    expected = numbers(sysfs, r'[0-9]{1,8}:[0-9]{1,8}', 10)
    if node is None:
        return 'node_unverified', None
    if not stat.S_ISCHR(node[0]):
        return 'wrong_file_type', None
    if expected is None:
        return 'sysfs_unverified', None
    if node[1:] != expected or not expected[0]:
        return 'device_number_mismatch', None
    return 'matched', expected


def inspect(adb, serial):
    def read(*args):
        result = execute([adb, '-s', serial, 'shell', *args])
        if result['status'] == 'ok':
            return result['stdout'].strip()
        return None

    if 'annibale' not in (read('getprop', 'ro.product.vendor.device'),
                          read('getprop', 'ro.product.device')):
        raise ValueError('Annibale identity unavailable. Stopped before hardware queries.')
    states = {}
    for name in MODULES:
        state = read('cat', '/sys/module/' + name + '/initstate')
        states[name] = state if state in ('live', 'coming', 'going') else 'unverified'
    checks = {}
    for _, _, _, name, _ in CHANNELS:
        if not re.fullmatch('[a-z0-9_]+', name) or name in checks:
            raise ValueError('Invalid GLINK device list')
        device = read('stat', '-c', '%f:%t:%T', '/dev/' + name)
        sysfs = read('cat', '/sys/class/glinkpkt/' + name + '/dev')
        checks[name] = compare_node(device, sysfs)
    counts = Counter(pair for _, pair in checks.values() if pair is not None)
    ports = {name: ('duplicate_device_number' if pair is not None and counts[pair] > 1 else status)
             for name, (status, pair) in checks.items()}
    return {'module_initstate': states, 'nodes': ports,
            'matched_nodes': sum(s == 'matched' for s in ports.values()),
            'expected_nodes': len(CHANNELS), 'traffic_tested': False,
            'scope': 'Device metadata only. Unverified entries may be inaccessible.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb', help='Path to adb')
    args = parser.parse_args()
    result = execute([args.adb, 'devices'])
    if result['status'] != 'ok':
        parser.exit(1, 'ADB device discovery failed. Check platform-tools.\n')
    try:
        report = inspect(args.adb, choose_device(result['stdout']))
    except ValueError as error:
        parser.exit(1, str(error) + '\n')
    print(json.dumps(report, indent=2, sort_keys=True))
    if report['matched_nodes'] != len(CHANNELS) or set(report['module_initstate'].values()) != {'live'}:
        parser.exit(2, 'Some metadata is unavailable or inconsistent. Review the report.\n')


if __name__ == '__main__':
    main()
