#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Reconcile one staged normal load plan against the two pinned vendor inventories.

Consumes trusted build and staging outputs. The input verification.json records
successful compilation. The stage, file hashes and load order are checked again.
This does not certify driver functionality, firmware, or boot readiness.
"""
import argparse
import hashlib
import json
from pathlib import Path

from annibale_recovery import compare_reference, validate
from annibale_services import BUILD_ONLY
from annibale_vendor_coverage import REFERENCE, verify_inventory
from check_annibale_rom_paths import digest
from plan_annibale_modules import PARTITIONS, module_name, resolve
from prepare_annibale_oss_policy import PROFILE, alias_record, extend
from verify_annibale_modules import module_info


def compare(required, built, staged):
    """Produce disjoint buckets. A partition move is never counted twice."""
    if not staged.keys() <= built or BUILD_ONLY.intersection(staged):
        raise ValueError('unbuilt or review-only module in stage')
    expected = {}
    for part, names in required.items():
        for name in names:
            if name in expected:
                raise ValueError('ambiguous reference placement: ' + name)
            expected[name] = part
    same, moved, omitted, missing = [], [], [], []
    for name, part in sorted(expected.items()):
        if name not in built:
            missing.append(name)
        elif name not in staged:
            omitted.append(name)
        elif staged[name] == part:
            same.append(name)
        else:
            moved.append({'name': name, 'reference': part, 'stage': staged[name]})
    return {'required': len(expected), 'same_name_built': len(expected) - len(missing),
            'same_name_staged': len(same) + len(moved), 'same_partition': same,
            'moved': moved, 'built_not_staged': omitted, 'no_same_name_build': missing,
            'outside_vendor_reference': sorted(staged.keys() - expected.keys())}


def verify_files(root, report, plan, magic):
    entries = plan['entries']
    records = report['modules']
    if (report.get('selected_module_count') != len(entries) or len(records) != len(entries)
            or len({m['name'] for m in records}) != len(entries)):
        raise ValueError('incorrect stage count or duplicate entry')
    staged = {}
    for expected, row in zip(entries, records):
        name = expected['name']
        if (name != row['name'] or expected['destination'] != row['destination']
                or expected['sha256'] != row['source_sha256']):
            raise ValueError('unexpected source, ownership or order: ' + name)
        path = root / expected['destination']
        if (path.is_symlink() or not path.resolve().is_relative_to(root.resolve())
                or digest(path) != row['installed_sha256']):
            raise ValueError('changed staged module: ' + name)
        info, _ = module_info(path)
        if info.get('name') != [name] or info.get('vermagic') != [magic]:
            raise ValueError('wrong ELF identity: ' + name)
        if plan.get('oss_profile') == PROFILE:
            recorded = {k: v for k, v in row.items() if k.startswith('board_') and k.endswith('_alias')}
            if recorded != alias_record(name, info.get('alias', ())):
                raise ValueError('wrong staged bus alias: ' + name)
        staged[name] = expected['partition']
    recovery = validate(root, report, plan)
    for part in PARTITIONS:
        directory = root / part / 'lib/modules'
        expected = [Path(e['destination']).name for e in entries if e['partition'] == part]
        physical = recovery if part == 'vendor_boot' and recovery else expected
        load = directory / 'modules.load'
        if (load.is_symlink() or not load.resolve().is_relative_to(root.resolve())
                or load.read_text().splitlines() != expected
                or {p.name for p in directory.glob('*.ko')} != set(physical)):
            raise ValueError('stage files or modules.load differ from resolved plan: ' + part)
    return staged


def audit(root, stage, verification, builtin, os4, *, system_reference=None, recovery_reference=None):
    report = json.loads((stage / 'validation.json').read_bytes())
    family = report.get('audio_variant')
    if (family not in ('tfa', 'sia') or report.get('status') != 'android_stage_passed'
            or report.get('oss_profile') != PROFILE or report.get('flashable') is not False
            or report.get('complete_device') is not False or report['release'] != verification['release']):
        raise ValueError('not a matching offline Annibale OSS stage')
    policy_file = root / 'Documentation/xiaomi' / f'annibale-spu-{family}-partitions.json'
    policy = extend(json.loads(policy_file.read_bytes()), os4_services=os4,
                    os4_connectivity=system_reference is not None)
    canonical = (json.dumps(policy, indent=2) + '\n').encode()
    if report['policy_sha256'] != hashlib.sha256(canonical).hexdigest():
        raise ValueError('policy mismatch, check audio family and OS4 service selection')
    names = {module_name(Path(line).stem) for line in builtin.read_text().splitlines()}
    plan = resolve(verification, policy, names)
    staged = verify_files(stage, report, plan, verification['vermagic'])
    required = verify_inventory(json.loads((root / 'configs' / REFERENCE).read_bytes()))
    extra = {}
    if 'recovery' in report:
        extra['recovery'] = report['recovery']
    if recovery_reference is not None:
        if 'recovery' not in report:
            raise ValueError('recovery reference requires a recovery stage')
        selected = set(plan['partitions']['vendor_boot']).union(report['recovery']['added'])
        comparison = compare_reference(recovery_reference.read_bytes(), selected, set(verification['modules']))
        if comparison['reference'] != ('hyperos4' if os4 else 'aosp'):
            raise ValueError('wrong recovery reference for this profile')
        extra['recovery_reference'] = comparison
    if system_reference is not None:
        from annibale_system_dlkm import compare_stock
        extra['os4_system'] = compare_stock(system_reference, verification, staged)
    return {**extra, 'release': report['release'], 'audio_variant': family, 'os4_services': os4,
            'staged_total': len(staged), 'flash_ready': False, 'runtime_verified': False,
            'references': {rom: compare(parts, set(verification['modules']), staged)
                           for rom, parts in required.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--verification', required=True, type=Path)
    parser.add_argument('--modules-builtin', required=True, type=Path)
    parser.add_argument('--os4-services', action='store_true')
    parser.add_argument('--os4-connectivity-reference', type=Path,
                        help='OS4 system_dlkm module directory for a --os4-connectivity stage')
    parser.add_argument('--recovery-reference', type=Path,
                        help='matching original modules.load.recovery for an optional recovery stage')
    args = parser.parse_args()
    result = audit(Path(__file__).resolve().parents[1], args.stage,
                   json.loads(args.verification.read_bytes()), args.modules_builtin, args.os4_services,
                   system_reference=args.os4_connectivity_reference,
                   recovery_reference=args.recovery_reference)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
