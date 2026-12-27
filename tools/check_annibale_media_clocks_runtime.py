#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Inspect Sun clock bindings on one authorized USB Annibale without root.

Exit 0 means the expected metadata was observed, 1 means no eligible target
and 2 means incomplete or inconsistent evidence. No clock, PM or wakeup
controls are accessed. A runtime PM snapshot cannot establish clock rates,
camera operation, sleep transitions or power consumption.
"""
import argparse
import json
import posixpath
import re
import shlex
import stat

from annibale_media_clocks import BIST, CAM, DISPLAY, DISPLAY_MX, EVA, VIDEO
from capture_annibale_boot_readiness import execute
from check_annibale_observers_runtime import DT_BASE, PLATFORM, classify, compare, expected_release


CLOCKS = {
    'camcc_sun': ('cam_cc-sun', CAM),
    'cambistmclkcc_sun': ('cam_bist_mclk_cc-sun', BIST),
    'evacc_sun': ('eva_cc-sun', EVA),
    'videocc_sun': ('video_cc-sun', VIDEO),
    'dispcc_sun': ('disp_cc-sun', DISPLAY),
}
# ADB joins shell arguments. Quote this constant ERE for the device shell.
MODULE_FILTER = shlex.quote('^(' + '|'.join(CLOCKS) + ')[[:space:]]')
STATES = ('active', 'suspended', 'resuming', 'suspending', 'unsupported', 'error')


def module_states(read):
    states = dict.fromkeys(CLOCKS, 'unknown')
    raw = read('grep', '-E', MODULE_FILTER, '/proc/modules')
    for line in (raw or '').splitlines():
        fields = line.split()
        if not fields or fields[0] not in CLOCKS:
            continue
        name = fields[0]
        if (states[name] != 'unknown' or len(fields) < 6 or not re.fullmatch('[1-9][0-9]*', fields[1])
                or fields[4] not in ('Live', 'Loading', 'Unloading')
                or not re.fullmatch('0x[0-9a-fA-F]+', fields[5])):
            states[name] = 'inconsistent'
        else:
            states[name] = fields[4].lower()
    return states


def binding(read, name, driver, node, *, child=False):
    module = '/sys/module/' + name
    drv = PLATFORM + '/drivers/' + driver
    # of_device_make_bus_id() uses the translated reg of the nearest ancestor.
    # The MX child has no reg, so its full node name follows the parent bus ID.
    device = (DISPLAY if child else node).split('@')[1] + '.clock-controller'
    parent = '/sys/devices/platform/soc/'
    if child:
        parent += device + '/'
        device += ':' + posixpath.basename(node)
    physical = parent + device
    dev = PLATFORM + '/devices/' + device

    def link(path, expected, base=None):
        raw = read('readlink', path)
        if not raw:
            return 'unknown'
        resolved = posixpath.normpath(posixpath.join(base or posixpath.dirname(path), raw))
        return compare(resolved, expected)

    registration = {
        'driver_module': link(drv + '/module', module),
        'module_driver': link(module + '/drivers/platform:' + driver, drv),
    }
    links = {'platform_device': link(dev, physical),
             'driver_device': link(drv + '/' + device, physical),
             'device_driver': 'unknown', 'of_node': 'unknown'}
    power, status = 'unknown', 'unknown'
    if links['platform_device'] == 'matched':
        links['device_driver'] = link(dev + '/driver', drv, physical)
        links['of_node'] = link(dev + '/of_node', DT_BASE + node, physical)
        mode = read('stat', '-c', '%f', dev + '/power')
        if mode and re.fullmatch('[0-9a-fA-F]{1,8}', mode):
            power = 'present' if stat.S_ISDIR(int(mode, 16)) else 'wrong_type'
        if power == 'present' and set(links.values()) == {'matched'}:
            # runtime_status_show() reports cached PM state without resuming the device.
            value = read('cat', dev + '/power/runtime_status')
            if value in STATES:
                status = value
    return {'registration': registration, 'binding': links, 'power_directory': power,
            'runtime_status': status}


def inspect(adb):
    def read(*args):
        item = execute([adb, '-d', 'shell', *args])
        if item['status'] == 'ok' and not item.get('stderr'):
            return item['stdout'].strip()
        return None

    def target():
        vendor = read('getprop', 'ro.product.vendor.device')
        product = read('getprop', 'ro.product.device')
        if None in (vendor, product) or (vendor or product) != 'annibale':
            raise ValueError('One authorized USB Annibale is required.')
        return vendor, product

    identity = target()
    release = read('uname', '-r')
    before = module_states(read)
    records = {}
    for name, (driver, node) in CLOCKS.items():
        state = read('cat', '/sys/module/' + name + '/initstate')
        row = records[name] = binding(read, name, driver, node)
        row['initstate'] = state if state in ('live', 'coming', 'going') else 'unknown'
        if name == 'dispcc_sun':
            row['mx'] = binding(read, name, 'disp_cc_mx-sun', DISPLAY_MX,
                                child=True)
    after = module_states(read)
    final = read('uname', '-r')
    if target() != identity:
        raise ValueError('Target identity changed during inspection.')
    version = compare(release, expected_release())
    if not release or not final:
        version = 'unknown'
    elif final != release:
        version = 'changed'
    complete = version == 'matched'
    for name, row in records.items():
        states = dict(proc_start=before[name], proc_end=after[name], initstate=row['initstate'])
        row.update(states)
        for item in (row, row.get('mx')):
            if item is None:
                continue
            item['evidence'] = classify({**item, **states})
            # Only the primary controller calls qcom_cc_runtime_init(). MX
            # uses its parent's regmap and has no independent PM callbacks.
            allowed = ('active', 'suspended') if item is row else ('active', 'suspended', 'unsupported')
            if item['evidence'] != 'bound' or item['runtime_status'] not in allowed:
                complete = False
    return {'kernel_release': version, 'clocks': records, 'metadata_complete': complete,
            'hardware_verified': False, 'pm_behavior_tested': False,
            'scope': 'Binding and runtime PM metadata only. Unknown fields may be inaccessible.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb', help='Path to adb')
    args = parser.parse_args()
    try:
        report = inspect(args.adb)
    except ValueError as exc:
        parser.exit(1, str(exc) + '\n')
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report['metadata_complete']:
        parser.exit(2, 'Clock metadata is incomplete or inconsistent. Review the report.\n')


if __name__ == '__main__':
    main()
