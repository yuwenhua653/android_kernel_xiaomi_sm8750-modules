#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Read-only, non-root ADB capture for annibale boot qualification (Python 3.8+)."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

PROPERTIES = (
    'ro.product.device', 'ro.product.vendor.device', 'ro.product.odm.device',
    'ro.build.fingerprint', 'ro.vendor.build.fingerprint', 'ro.build.version.incremental',
    'ro.build.version.release', 'ro.build.version.sdk', 'ro.build.version.security_patch',
    'ro.boot.slot_suffix', 'ro.boot.verifiedbootstate', 'ro.boot.flash.locked',
    'ro.boot.vbmeta.device_state', 'ro.boot.avb_version', 'ro.boot.hardware',
    'ro.boot.boot_devices', 'ro.boot.dynamic_partitions', 'ro.boot.force_normal_boot',
    'ro.boot.load_modules_parallel', 'sys.boot_completed', 'vendor.all.modules.ready',
    'ro.bootmode', 'ro.boot.mode', 'init.svc.recovery', 'init.svc.fastbootd',
    'init.svc.zygote',
)
MOUNTS = {'/', '/data', '/metadata', '/vendor', '/vendor_dlkm', '/system_dlkm', '/odm'}
TOUCH_NAMES = {'goodix_ts', 'fts', 'fts_ts', 'focaltech', 'focaltech_ts'}
AMP_DRIVERS = {'tfa98xx': ('0036', '0034'), 'sipa': ('006e', '006c')}
PUMP_DRIVER = 'sc8581_charger_pump'
CHARGER_MODULE = 'mca_business_charger_comp'
# Keep this standalone script usable without the source tree. Pinned to
# Documentation/xiaomi/annibale-os406-live-baseline.json.
BASELINE = {
    'ro.build.version.incremental': 'OS4.0.6.0.XPKCNXM',
    'ro.build.fingerprint': 'Redmi/annibale/annibale:17/CP2A.260605.016/OS4.0.6.0.XPKCNXM:user/release-keys',
    'ro.vendor.build.fingerprint': 'Redmi/annibale/annibale:15/AQ3A.250226.002/OS4.0.6.0.XPKCN:user/release-keys',
}


def execute(argv, timeout=12):
    try:
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, check=False)
        return {'status': 'ok' if result.returncode == 0 else 'error',
                'returncode': result.returncode,
                'stdout': result.stdout.decode('utf-8', errors='replace').strip(),
                'stderr': result.stderr.decode('utf-8', errors='replace').strip()}
    except subprocess.TimeoutExpired:
        return {'status': 'timeout', 'stdout': '', 'stderr': 'command timed out'}
    except OSError as error:
        return {'status': 'error', 'stdout': '', 'stderr': type(error).__name__}


def choose_transport(output, *, allow_recovery=False):
    lines = output.splitlines()
    rows = [line.split() for line in lines[1:] if line.strip()]
    states = ('device', 'recovery') if allow_recovery else ('device',)
    if (not lines or lines[0].strip() != 'List of devices attached' or
            len(rows) != 1 or len(rows[0]) != 2 or rows[0][1] not in states):
        raise ValueError('Connect exactly one authorized ADB device; unlock the screen and accept USB debugging.')
    return tuple(rows[0])


def choose_device(output):
    # Also used by trial/install tools. Only the standalone reader accepts recovery.
    return choose_transport(output)[0]


def filtered_mounts(raw):
    result = []
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[1] in MOUNTS:
            result.append({'mountpoint': fields[1], 'filesystem': fields[2],
                           'read_only': 'ro' in fields[3].split(',')})
    return result


def module_names(raw):
    return sorted({fields[0] for fields in map(str.split, raw.splitlines())
                   if len(fields) >= 6 and fields[4] == 'Live' and
                   re.fullmatch(r'[A-Za-z0-9_]+', fields[0])})


def boot_phase(properties, transport):
    # The ready flag is loader-specific; stock can omit it even after boot.
    modes = {properties.get('ro.bootmode'), properties.get('ro.boot.mode')}
    fastbootd = properties.get('init.svc.fastbootd') == 'running'
    recovery = fastbootd or transport == 'recovery' or 'recovery' in modes or (
        properties.get('init.svc.recovery') == 'running')
    complete = properties.get('sys.boot_completed') == '1'
    android = complete or properties.get('init.svc.zygote') == 'running'
    if sum((recovery, android, 'charger' in modes)) > 1:
        return 'conflicting'
    if recovery:
        return 'fastbootd' if fastbootd else 'recovery'
    if 'charger' in modes:
        return 'charger'
    if android:
        return 'android_boot_completed' if complete else 'android_starting'
    return 'unknown'


def pump_identity(status, value):
    """Classify only the driver's cached master ID, independent of probe success."""
    model, state = 'unknown', 'unknown'
    if status == 'ok':
        if value in ('SC8585', 'SY6541'):
            model, state = value, 'identified_in_driver'
        elif value in ('read_error', 'conflicting'):
            state = value
    return {'pump_model': model, 'pump_model_status': state, 'charging_qualified': False}


def driver_bindings(listings, *, master_status=None, master_value=None):
    """Summarize sysfs links and the cached identity without querying I2C."""
    def buses(driver, address):
        return {s.split('-')[0] for s in listings[driver].splitlines()
                if re.fullmatch(r'[0-9]+-' + address, s)}

    result = {}
    for driver, (left, right) in AMP_DRIVERS.items():
        result[driver + '_pair_bound'] = (None if listings[driver] is None else
                                          bool(buses(driver, left) & buses(driver, right)))
    # The SIA left speaker also uses 0x6e, on a different bus. The SC driver
    # accepts multiple IDs and a rejected probe has no binding at all.
    result['pump_driver_bound_at_006e'] = (None if listings[PUMP_DRIVER] is None else
                                            bool(buses(PUMP_DRIVER, '006e')))
    result.update(pump_identity(master_status, master_value))
    result['amplifier_hardware_verified'] = False
    return result


def matches_device(properties):
    # Recovery can lack vendor properties. Never accept conflicting identities.
    devices = {properties.get('ro.product.device'), properties.get('ro.product.vendor.device')}
    devices.discard('')
    devices.discard(None)
    return devices == {'annibale'} and properties.get('ro.product.odm.device') in (None, '', 'annibale')


def assess(properties, mounts):
    data = {m['filesystem'] for m in mounts if m['mountpoint'] == '/data'}
    return {'device_matches': matches_device(properties),
            'userdata_filesystems': sorted(data),
            'userdata_check': 'blocked_mifs_not_in_candidate' if 'mifs' in data else
            'f2fs_observed' if data == {'f2fs'} else 'needs_review',
            'firmware_matches_baseline': matches_device(properties) and
            all(properties.get(name) == value for name, value in BASELINE.items()),
            'flash_ready': False,
            'note': 'Read-only evidence; unlocked properties do not prove a safe installation or restore method.'}


def capture(adb, serial, *, transport='device'):
    def shell(*args):
        item = execute([adb, '-s', serial, 'shell', *args])
        # Partial output from a failed command is not an observation. Transport
        # diagnostics can include identifiers; retain only status/returncode.
        item['stdout'] = item['stdout'].replace(serial, '[device]') if item['status'] == 'ok' else ''
        item['stderr'] = ''
        return item

    report = {'schema_version': 1, 'capture_utc': datetime.now(timezone.utc).isoformat(),
              'mode': 'read_only_no_root', 'queries': {}, 'properties': {}}
    for index, name in enumerate(PROPERTIES):
        if index % 6 == 0:
            print('Reading boot properties %d/%d...' % (index + 1, len(PROPERTIES)), flush=True)
        item = shell('getprop', name)
        report['queries'][name] = item
        report['properties'][name] = item['stdout'] if item['status'] == 'ok' else None
    if not matches_device(report['properties']):
        report['assessment'] = {'flash_ready': False, 'device_matches': False,
                                'note': 'Device identity is not annibale; hardware collection stopped.'}
        return report
    print('Reading kernel, mount and module evidence...', flush=True)
    for name, command in (
        ('kernel_release', ('uname', '-r')),
        ('selinux', ('getenforce',)),
        ('kernel_tainted', ('cat', '/proc/sys/kernel/tainted')),
        ('module_signature_enforced', ('cat', '/sys/module/module/parameters/sig_enforce')),
        ('device_tree_model', ('cat', '/sys/firmware/devicetree/base/model')),
        ('device_tree_compatible', ('cat', '/sys/firmware/devicetree/base/compatible')),
        ('panel_name', ('cat', '/sys/class/drm/card0-DSI-1/panel_name')),
        ('panel_id', ('cat', '/sys/class/drm/card0-DSI-1/panel_id')),
        # Read metadata only. Opening a camera device can alter driver state.
        ('mi_cam_sched_node', ('ls', '-ldnZ', '/dev/mi_cam_sched')),
        ('camlog_node', ('ls', '-ldnZ', '/dev/camlog')),
        ('cam_msger_node', ('ls', '-ldnZ', '/dev/cam_msger')),
        ('cam_intentaware_fsys_node', ('ls', '-ldnZ', '/dev/cam_intentaware_fsys')),
    ):
        report['queries'][name] = shell(*command)
    # Compare the installed files with the stage independently of /proc/modules.
    for module in ('rmnet_offload', 'rmnet_core', 'rmnet_shs', 'mi_cam', 'cameralog', 'cameramsger',
                   'goodix_core', 'xiaomi_touch'):
        report['queries'][module + '_file_sha256'] = shell(
            'sha256sum', '/vendor/lib/modules/' + module + '.ko')
    for module in ('goodix_core', 'xiaomi_touch'):
        report['queries'][module + '_ramdisk_sha256'] = shell(
            'sha256sum', '/lib/modules/' + module + '.ko')
    mounts = shell('cat', '/proc/mounts')
    report['mounts'] = filtered_mounts(mounts.pop('stdout'))
    report['queries']['mounts'] = mounts
    modules = shell('cat', '/proc/modules')
    report['loaded_module_names'] = module_names(modules.pop('stdout'))
    report['queries']['modules'] = modules
    inputs = shell('cat', '/sys/class/input/input*/name')
    # Input names may contain personal Bluetooth names: retain only known touch vendors.
    report['touch_input_names'] = [line for line in inputs.pop('stdout').splitlines()
                                   if line in TOUCH_NAMES]
    report['queries']['touch_inputs'] = inputs

    def recovery_option(module, name):
        # Older builds may not expose this parameter. Missing or unreadable
        # values are unknown, even when the module is listed in /proc/modules.
        item = shell('cat', '/sys/module/' + module + '/parameters/' + name)
        value = {'Y': True, 'N': False}.get(item.pop('stdout'))
        report['queries'][name] = item
        return value

    coords = recovery_option('goodix_core', 'recovery_coords')
    no_buck = recovery_option(CHARGER_MODULE, 'recovery_no_buck')
    listings = {}
    for driver in (*AMP_DRIVERS, PUMP_DRIVER):
        item = shell('ls', '-1', '/sys/bus/i2c/drivers/' + driver)
        raw = item.pop('stdout')
        listings[driver] = raw if item['status'] == 'ok' else None
        report['queries']['bindings_' + driver] = item
    # SY6541 can be identified before the SC driver declines to bind.
    # Stock and older OSS kernels may not expose this read-only attribute.
    master = shell('cat', '/sys/bus/i2c/drivers/' + PUMP_DRIVER + '/master_model')
    bindings = driver_bindings(listings, master_status=master['status'], master_value=master.pop('stdout'))
    report['queries']['master_model'] = master
    phase = boot_phase(report['properties'], transport)
    expect_disabled = phase in ('android_starting', 'android_boot_completed', 'charger')
    report['assessment'] = {
        **assess(report['properties'], report['mounts']),
        'boot_phase': phase,
        'driver_bindings': bindings,
        'touch': {
            'goodix_core_listed': ('goodix_core' in report['loaded_module_names']
                                   if modules['status'] == 'ok' else None),
            'recovery_coords': coords,
            'unexpected_recovery_coords': coords if expect_disabled else None,
            'goodix_ts_name_seen': ('goodix_ts' in report['touch_input_names']
                                    if inputs['status'] == 'ok' else None),
            'coordinate_events_verified': False,
        },
        'charger': {
            'mca_business_charger_comp_listed': (CHARGER_MODULE in report['loaded_module_names']
                                                  if modules['status'] == 'ok' else None),
            'recovery_no_buck': no_buck,
            'unexpected_recovery_no_buck': no_buck if expect_disabled else None,
        },
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb', help='Uses PATH by default; may supply an adb executable path')
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent / 'results')
    args = parser.parse_args()
    adb = shutil.which(args.adb)
    if not adb:
        parser.exit(1, 'ADB was not found. Install platform-tools and add adb to PATH.\n')
    devices = execute([adb, 'devices'])
    if devices['status'] != 'ok':
        parser.exit(1, 'ADB device discovery failed. Check the cable and platform-tools.\n')
    try:
        serial, transport = choose_transport(devices['stdout'], allow_recovery=True)
    except ValueError as error:
        parser.exit(1, str(error) + '\n')
    print('Collecting read-only boot evidence; no root, reboot, flashing or phone writes.')
    report = capture(adb, serial, transport=transport)
    args.output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target = args.output / ('annibale-boot-readiness-' + stamp + '.zip')
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('readiness.json', json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('SEND THIS ZIP: ' + str(target.resolve()))
    print(json.dumps(report['assessment'], ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
