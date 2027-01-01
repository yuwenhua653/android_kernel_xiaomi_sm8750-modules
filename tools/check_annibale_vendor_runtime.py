#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check scoped native loader service ownership and firmware search wiring.

This is a source-text contract, not Android init parsing, HAL ABI or SELinux
compilation. It never starts services, loads firmware or changes a vendor tree.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex

from annibale_ramdisk import require
from annibale_recovery import DEFERRED, check_indexes
from annibale_recovery_handoff import RAMDISK, recovery_modules, recovery_touch
from build_annibale_native_images import check_fstab
from plan_annibale_modules import PARTITIONS, module_name, softdeps
from prepare_annibale_rom_handoff import LOADER_RUNTIME_PACKAGES
from verify_annibale_modules import module_info
from annibale_module_parameters import module_parameters

SERVICES = {'gki.modprobe':'system_dlkm_modprobe.sh', 'vendor.modprobe':'vendor_modprobe.sh'}


def check_service_owners(files):
    """Report all selected owners; an override is not silently accepted as safe."""
    owners = {}
    for filename, text in files.items():
        for section in sections(text):
            head = section['head']
            if head[0] != 'service':
                continue
            require(len(head) >= 3, 'incomplete service declaration')
            owners.setdefault(head[1], []).append({
                'file': filename, 'command': head[2:],
                'override': ['override'] in section['body']})
    duplicates = {name: entries for name, entries in owners.items() if len(entries) > 1}
    return {'service_count': len(owners), 'duplicates': duplicates,
            'scope': 'Selected files only; complete platform init imports remain unverified'}


def logical_lines(text):
    pending = ''
    for line in text.splitlines():
        if not pending and line.lstrip().startswith('#'):
            continue
        # Android init supports backslash-newline continuation before tokenization.
        continued = len(line) - len(line.rstrip('\\'))
        if continued % 2:
            pending += line[:-1] + ' '
            continue
        yield pending + line
        pending = ''
    require(not pending, 'unterminated init continuation')


def sections(text):
    current = None
    for line in logical_lines(text):
        words = shlex.split(line, comments=True)
        if not words:
            continue
        if not line[0].isspace():
            if current is not None:
                yield current
            current = {'head':words,'body':[]}
        else:
            require(current is not None, 'init command outside a section')
            current['body'].append(words)
    if current is not None:
        yield current


def check_services(files):
    parsed = [(name, section) for name, text in files.items() for section in sections(text)]
    owners = {}
    for service, script in SERVICES.items():
        matches = [(n,s) for n,s in parsed if s['head'][:2] == ['service',service]]
        require(len(matches) == 1, 'missing/duplicate init service: '+service)
        name, section = matches[0]
        require(section['head'] == ['service',service,'/vendor/bin/'+script], 'changed loader service executable')
        body = section['body']
        for expected in (['user','root'], ['group','root','system'], ['disabled'], ['oneshot'], ['seclabel','u:r:vendor_modprobe:s0']):
            require(body.count(expected) == 1, 'changed loader service credentials/lifecycle: '+service)
        for option in ('user','group','seclabel'):
            require(sum(bool(v) and v[0] == option for v in body) == 1, 'duplicate service option')
        require(not any(v[0] in ('override','onrestart','reboot_on_failure') for v in body), 'unreviewed loader service behavior')
        owners[service] = name
    starts = [(n,s,i,v) for n,s in parsed for i,v in enumerate(s['body'])
              if len(v)>1 and v[0] in ('start','exec_start','restart') and v[1] in SERVICES]
    require(len(starts) == 2, 'duplicate/missing loader start actions')
    first, second = starts
    require(first[0] == second[0] and first[1] is second[1] and first[1]['head'] == ['on','early-init']
            and first[3] == ['exec_start','gki.modprobe'] and second[3] == ['start','vendor.modprobe']
            and first[2] < second[2], 'loader start ordering changed')
    waits = [(n,s) for n,s in parsed if ['wait_for_prop','vendor.all.modules.ready','1'] in s['body']]
    normal_waits = [(n,s) for n,s in waits if s['head'] == ['on','post-fs-data']]
    require(len(normal_waits) == 1, 'missing/changed normal ready barrier')
    require(all(s['head'] in (['on','post-fs-data'], ['on','init','&&','property:ro.boot.mode=charger']) for n,s in waits),
            'unreviewed ready barrier action')
    require(not any(v[:2] == ['setprop','vendor.all.modules.ready'] for n,s in parsed for v in s['body']),
            'init must not bypass loader readiness')
    return {'service_owners':owners,'start_action':first[0],'ready_barriers':[{'file':n,'trigger':s['head']} for n,s in waits],
            'charger_verified':False}


def check_firmware(ueventd, directories, fstab):
    imports = [shlex.split(l,comments=True) for l in ueventd.splitlines()]
    require(imports.count(['import','/vendor/etc/fw_dir.ueventd.qcom.rc']) == 1, 'firmware search file not imported once')
    paths = [w[1:] for l in directories.splitlines() if (w:=shlex.split(l,comments=True)) and w[0]=='firmware_directories']
    require(len(paths)==1 and set(paths[0]) == {'/vendor/firmware_mnt/image/','/vendor/modem_firmware/image/'},
            'reviewed firmware search directories changed')
    rows = check_fstab(fstab)
    return {'search_paths':paths[0], 'fstab_rows':len(rows), 'firmware_bytes_verified':False}


def handoff_inventory(handoff, *, expected_release=None):
    """Return the normal owners and the separately validated first-stage recovery order."""
    stage = handoff / 'modules'
    early = stage / RAMDISK
    recovery_list = early / 'modules.load.recovery'
    has_recovery = recovery_list.exists() or recovery_list.is_symlink()
    normal_count = 0
    entries = []
    inventory = {}
    vermagic = None
    versions = {}
    dependencies = {}
    soft = {}
    for partition in PARTITIONS:
        directory = stage / partition / 'lib/modules'
        require(directory.is_dir() and not directory.is_symlink(), 'missing handoff module directory: '+partition)
        load = directory / 'modules.load'
        require(load.is_file() and not load.is_symlink(), 'missing or linked module list: '+partition)
        loaded = load.read_text().splitlines()
        present = {p.name for p in directory.glob('*.ko')}
        require(loaded and len(loaded) == len(set(loaded)) and set(loaded) <= present,
                'invalid normal module list: '+partition)
        # Preserve modules.load order for Make. Unlisted late modules remain
        # visible to the init audit, but never mark recovery copies preloaded.
        if directory == early:
            normal_count = len(loaded)
        extra = [] if directory == early and has_recovery else sorted(present.difference(loaded))
        for filename in loaded + extra:
            path = directory / filename
            require(path.is_file() and not path.is_symlink(), 'missing or linked module: '+filename)
            info, imports = module_info(path)
            name = module_name(path.stem)
            require(info['name'] == [name], 'handoff ELF name mismatch: '+filename)
            require(name not in inventory, 'duplicate handoff module: '+name)
            if vermagic is None:
                vermagic = info['vermagic'][0]
                require(vermagic.split() and
                        (expected_release is None or vermagic.split()[0] == expected_release),
                        'wrong handoff kernel release')
            require(info['vermagic'] == [vermagic], 'mixed handoff vermagic: '+name)
            # A handoff has no Module.symvers. Shared versioned imports must
            # still agree across partitions, including module_layout.
            for symbol, crc in imports.items():
                require(versions.setdefault(symbol, crc) == crc, 'handoff import CRC differs: '+symbol)
            dependencies[name] = {module_name(dep) for dep in info['depends'][0].split(',') if dep}
            soft[name] = softdeps(info.get('softdep', ()))
            parameters = module_parameters(path)
            inventory[name] = {'partition': partition, 'filename': path.name,
                'parameters': sorted(parameters),
                'parameter_metadata': parameters,
                'preloaded': path.name in loaded,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
            entries.append({'name': name, 'partition': partition,
                            'destination': path.relative_to(stage).as_posix(),
                            'installed_sha256': inventory[name]['sha256']})
    for name, required in dependencies.items():
        require(required <= inventory.keys(), 'unresolved handoff dependency: '+name)
    recovery = recovery_modules(stage, entries)
    if recovery:
        # recovery_modules checks the exact early file set, ordered prefix,
        # vendor ownership, byte identity, and Goodix parameter isolation.
        for filename in recovery[normal_count:]:
            name = module_name(Path(filename).stem)
            require(inventory[name]['preloaded'], 'recovery copy lacks normal load owner: '+name)
        require(not DEFERRED.intersection(module_name(Path(n).stem) for n in recovery),
                'unreviewed recovery charging driver')
        for index in ('modules.dep', 'modules.softdep'):
            require((early / index).is_file() and not (early / index).is_symlink(),
                    'missing or linked recovery index: '+index)
        # Cross-check the generated indexes against ELF, so a truncated
        # modules.dep line cannot silently drop an essential provider.
        selected = {module_name(Path(n).stem) for n in recovery}
        edges = []
        for name in selected:
            require(dependencies[name] <= selected, 'recovery dependency not staged: '+name)
            for dep in dependencies[name]:
                edges.append({'before': dep, 'after': name, 'kind': 'hard'})
            for mode, targets in soft[name].items():
                for dep in targets:
                    if dep not in inventory:  # built-in providers have no .ko
                        continue
                    require(dep in selected, 'recovery soft dependency not staged: '+name)
                    before, after = (dep, name) if mode == 'pre' else (name, dep)
                    edges.append({'before': before, 'after': after, 'kind': 'soft-'+mode})
        check_indexes(early, recovery, normal_count, plan={'ordering_edges': edges})
    return inventory, recovery


def module_inventory(handoff):
    return handoff_inventory(handoff)[0]


def check_module_actions(files, inventory):
    """Check explicit init commands, not shell script contents or live triggers."""
    records, issues, other_parameter_writes = [], [], []
    directories = {'/vendor/lib/modules': 'vendor_dlkm',
                   '/system/vendor/lib/modules': 'vendor_dlkm',
                   '/vendor_dlkm/lib/modules': 'vendor_dlkm',
                   '/system/lib/modules': 'system_dlkm',
                   '/system_dlkm/lib/modules': 'system_dlkm',
                   '/lib/modules': 'vendor_boot'}
    for filename, text in files.items():
        for section in sections(text):
            for words in section['body']:
                command = words
                if words[0] in ('exec', 'exec_background') and '--' in words:
                    command = words[words.index('--')+1:]
                if command and command[0] == 'write' and len(command) >= 2 and command[1].startswith('/sys/module/') and '/parameters/' in command[1]:
                    rules = {
                        '/sys/module/qca_cld3_kiwi_v2/parameters/con_mode': {
                            'vendor.wifi.ftmd.load=true': '5', 'vendor.wifi.ftmd.load=false': '0'},
                        '/sys/module/rmnet_perf/parameters/rmnet_perf_opt_mode': {
                            'persist.vendor.data.perf_ko_load=1': 'all',
                            'persist.vendor.data.perf_ko_load=2': 'udp',
                            'persist.vendor.data.perf_ko_load=3': 'all'},
                        '/sys/module/qcom_ramdump/parameters/enable_dump_collection': {
                            'persist.vendor.ssr.enable_ramdumps=1': '1',
                            'persist.vendor.ssr.enable_ramdumps=0': '0'},
                    }
                    target = command[1]
                    if target not in rules:
                        other_parameter_writes.append({'file': filename, 'trigger': section['head'], 'command': words})
                        issues.append({'file': filename, 'trigger': section['head'], 'kind': 'unreviewed_parameter_write', 'path': target})
                        continue
                    name, param = target.split('/')[3], target.split('/')[5]
                    module = inventory.get(name)
                    errors = []
                    if module is None:
                        errors.append({'kind': 'module_not_packaged', 'module': name})
                    else:
                        meta = module.get('parameter_metadata', {}).get(param)
                        if meta is None or not meta['permission'] & 0o200:
                            errors.append({'kind': 'missing_writable_callback_parameter', 'module': name, 'parameter': param})
                        if not module['preloaded'] or module['partition'] != 'vendor_dlkm':
                            errors.append({'kind': 'controlled_module_not_preloaded'})
                    triggers = {('on', 'property:'+prop, '&&', 'property:vendor.all.modules.ready=1'): value
                                for prop, value in rules[target].items()}
                    value = triggers.get(tuple(section['head']))
                    if value is None or command != ['write', target, value]:
                        errors.append({'kind': 'unreviewed_parameter_trigger_or_value'})
                    records.append({'file': filename, 'trigger': section['head'], 'command': words,
                                    'action': 'write_parameter', 'modules': [name], 'issues': errors})
                    issues.extend({'file': filename, 'trigger': section['head'], **item} for item in errors)
                    continue
                if not command or command[0].rsplit('/', 1)[-1] not in ('insmod', 'modprobe', 'rmmod'):
                    continue
                action = command[0].rsplit('/', 1)[-1]
                record = {'file': filename, 'trigger': section['head'], 'command': words,
                          'action': action, 'modules': [], 'issues': []}
                def issue(kind, **details):
                    record['issues'].append({'kind': kind, **details})
                params, names, directory, remove = [], [], None, action == 'rmmod'
                args = command[1:]
                if action == 'modprobe':
                    i, all_modules = 0, False
                    while i < len(args):
                        arg = args[i]
                        if arg == '-d' and i+1 < len(args):
                            directory = args[i+1].rstrip('/'); i += 2; continue
                        if arg in ('-a', '-b', '-r'):
                            all_modules |= arg == '-a'; remove |= arg == '-r'
                        elif arg.startswith('-'):
                            issue('unreviewed_modprobe_option', option=arg)
                        elif '=' in arg:
                            params.append(arg.split('=', 1)[0])
                        else:
                            names.append(arg.removesuffix('.ko'))
                        i += 1
                    if params and (len(names) != 1 or all_modules):
                        issue('ambiguous_module_parameters')
                elif args:
                    path = args[0]
                    directory = path.rsplit('/', 1)[0] if '/' in path else None
                    names = [path.rsplit('/', 1)[-1].removesuffix('.ko')]
                    params = [p.split('=', 1)[0] for p in args[1:]]
                if not names:
                    issue('no_explicit_module')
                if not remove and directory not in directories:
                    issue('unreviewed_module_directory', directory=directory)
                for raw_name in names:
                    name = raw_name.replace('-', '_')
                    record['modules'].append(name)
                    module = inventory.get(name)
                    if module is None:
                        issue('module_not_packaged', module=name)
                        continue
                    if directory in directories and module['partition'] != directories[directory]:
                        issue('module_partition_mismatch', module=name, packaged=module['partition'])
                    for param in params:
                        if (name, param.replace('-', '_')) in {
                                ('goodix_core', 'recovery_coords'),
                                ('mca_business_charger_comp', 'recovery_no_buck')}:
                            issue('recovery_option_outside_first_stage', module=name, parameter=param)
                            continue
                        if param not in module['parameters']:
                            issue('unsupported_module_parameter', module=name, parameter=param)
                    if remove and module['preloaded']:
                        issue('preloaded_module_removal_unqualified', module=name)
                records.append(record)
                issues.extend({'file': filename, 'trigger': section['head'], **item}
                              for item in record['issues'])
    return {'status': 'module_action_review_required' if issues else 'explicit_module_actions_checked',
            'actions': records, 'issues': issues, 'scripts_scanned': False,
            'other_parameter_writes_unreviewed': other_parameter_writes,
            'properties_reached_on_device': False, 'runtime_verified': False}


def check_import(text, target):
    lines = [shlex.split(l,comments=True) for l in logical_lines(text)]
    require(lines.count(['import',target]) == 1, 'missing/duplicate init import: '+target)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--vendor',type=Path,required=True)
    ap.add_argument('--rom',type=Path,required=True)
    ap.add_argument('--handoff',type=Path,required=True)
    ap.add_argument('--report',type=Path,required=True)
    args=ap.parse_args()
    vendor=args.vendor/'proprietary/vendor/etc/init'
    files={str(p.relative_to(vendor)):p.read_text() for p in vendor.rglob('*.rc')}
    require(files, 'missing extracted init files')
    # Include device-owned hw files in duplicate-service detection.
    for p in (args.rom/'rootdir/etc').glob('init*.rc'):
        files['device/'+p.name]=p.read_text()
    odm = args.vendor/'proprietary/odm/etc/init'
    for p in odm.rglob('*.rc'):
        files['odm/'+str(p.relative_to(odm))]=p.read_text()
    result=check_services(files)
    check_import((args.rom/'rootdir/etc/init.qcom.rc').read_text(),'/vendor/etc/init/hw/init.target.rc')
    check_import((args.rom/'rootdir/etc/init.target.rc').read_text(),'/vendor/etc/init/hw/init.qti.kernel.rc')
    check_import((vendor/'hw/init.qti.kernel.rc').read_text(),'/vendor/etc/init/hw/init.qti.kernel.target.rc')
    result['firmware']=check_firmware((args.rom/'rootdir/etc/ueventd.qcom.rc').read_text(),
        (args.rom/'rootdir/etc/fw_dir.ueventd.qcom.rc').read_text(),
        (args.rom/'rootdir/etc/fstab.annibale-oss').read_text())
    packages=(args.handoff/'Product.mk').read_text().split()
    require(set(LOADER_RUNTIME_PACKAGES) <= set(packages), 'missing vendor shell/toolbox/toybox provider')
    result.update(status='scoped_vendor_runtime_passed',runtime_verified=False,rom_built=False,
                  runtime_packages=list(LOADER_RUNTIME_PACKAGES),init_files_checked=len(files),
                  init_sha256={n:hashlib.sha256(t.encode()).hexdigest() for n,t in files.items()})
    inventory, recovery = handoff_inventory(args.handoff)
    result['module_actions'] = check_module_actions(files, inventory)
    result['normal_module_count'] = len(inventory)
    if recovery:
        early = sum(m['partition'] == 'vendor_boot' for m in inventory.values())
        result['recovery'] = {'module_count': len(recovery), 'vendor_copies': len(recovery) - early,
                              'touch': recovery_touch(recovery), 'boot_verified': False,
                              'charging_qualified': False}
    result['all_service_owners'] = check_service_owners(files)
    if result['module_actions']['issues']:
        result['status'] = 'vendor_module_actions_need_review'
    if result['all_service_owners']['duplicates']:
        result['status'] = 'duplicate_init_services_need_review'
    args.report.write_text(json.dumps(result,indent=2)+'\n')
    print(result['status'] + '; no device execution')
    return int(bool(result['module_actions']['issues'] or result['all_service_owners']['duplicates']))


if __name__=='__main__':
    raise SystemExit(main())
