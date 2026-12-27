#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Explain omissions in four verified normal stages, without changing load lists.

Use the kernel and external output directories of a single build, the four
<common|os4>-<tfa|sia> stage directories and the complete native DT build.
Preserve the original literal OF alias counts. Report internal OF table
evidence separately. Neither detects all SCMI, AMBA, RPMSG or platform
services. Neither determines probe success or whether an omission is safe.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from annibale_native_dt import read_profile
from annibale_of_tables import internal_matches
from annibale_services import BUILD_ONLY
from audit_annibale_oss_stage import audit
from check_annibale_rom_paths import digest
from verify_annibale_modules import module_info, verify


def literal_aliases(aliases):
    keys = set()
    for alias in aliases:
        if not alias.startswith('of:N*T*C'):
            continue
        name = alias[len('of:N*T*C'):].removesuffix('C*')
        if name and not any(c in name for c in '*?[]'):
            keys.add(name)
    return keys


def index_tree(nodes, active):
    result = defaultdict(set)
    for path, props in nodes.items():
        if not props.get('compatible') or not active(nodes, path):
            continue
        for kind in props['compatible'].split(b'\0'):
            if kind:
                result[kind.decode()].add(path)
    return result


def indexes(images):
    from annibale_board import active
    from annibale_fdt import Fdt
    from annibale_media_clocks import check_clocks

    report = json.loads((images / 'validation.json').read_bytes())
    result = {}
    for family in ('tfa', 'sia'):
        trees = result[family] = {}
        for mode in ('default', 'native'):
            _, _, rows = read_profile(images, report, family, mode)
            if len(rows) != 8:
                raise ValueError('expected 8 boards per display mode')
            for base, sha in rows.items():
                path = images / f'{family}-{mode}' / f'{base}.dtb'
                if digest(path) != sha:
                    raise ValueError('different merged DTB: ' + str(path))
                nodes = Fdt(path.read_bytes()).nodes
                check_clocks(nodes, active)
                trees[f'{mode}/{base}'] = index_tree(nodes, active)
    return result


def required_closure(name, modules, selected):
    """List additional hard providers only, excluding the requested root."""
    todo = list(modules[name]['depends'])
    missing = set()
    while todo:
        provider = todo.pop()
        if provider not in modules:
            raise ValueError('unbuilt provider: ' + provider)
        if provider == name:
            raise ValueError('cycle involving ' + name)
        if provider not in selected and provider not in missing:
            missing.add(provider)
            todo.extend(modules[provider]['depends'])
    return sorted(missing)


def evidence(keys, trees):
    by_path = defaultdict(list)
    matched = set()
    for label, index in trees.items():
        paths = {p for key in keys for p in index.get(key, ())}
        if paths:
            matched.add(label)
            for path in sorted(paths):
                by_path[path].append(label)
    if not keys:
        status = 'no_literal_of_alias'
    elif not matched:
        status = 'no_active_match'
    elif len(matched) == len(trees):
        status = 'active_all'
    else:
        status = 'active_subset'
    return {'binding': status, 'matched_trees': len(matched),
            'active_paths': dict(by_path)}


def inspect(root, stages, trees, verified, builtin, system_reference=None):
    modules = verified['modules']
    cache = {}
    results = {}
    for rom, mode in (('aosp', 'common'), ('hyperos4', 'os4')):
        for family in ('tfa', 'sia'):
            tag = mode + '-' + family
            stage = stages / tag
            opts = {'system_reference': system_reference} if system_reference and mode == 'os4' else {}
            report = audit(root, stage, verified, builtin, mode == 'os4', **opts)
            if report['audio_variant'] != family:
                raise ValueError('audio family mismatch: ' + tag)
            ref = report['references'][rom]
            selected = {r['name'] for r in json.loads((stage / 'validation.json').read_bytes())['modules']}
            if len(selected) != report['staged_total']:
                raise ValueError('stage changed during review')
            rows = {}
            counts = Counter()
            internal = Counter()
            for name in ref['built_not_staged']:
                if name not in cache:
                    rec = modules[name]
                    path = Path(rec['path'])
                    if digest(path) != rec['sha256']:
                        raise ValueError('different module after verification: ' + name)
                    info, _ = module_info(path)
                    exported = literal_aliases(info.get('alias', ()))
                    cache[name] = exported, internal_matches(path, exported)
                aliases, tables = cache[name]
                row = evidence(aliases, trees[family])
                if tables:
                    detail = evidence(tables, trees[family])
                    detail['symbols'] = tables
                    row['internal_of'] = detail
                    internal[detail['binding']] += 1
                row['review_only'] = name in BUILD_ONLY
                row['extra_hard_providers'] = required_closure(name, modules, selected)
                rows[name] = row
                counts[row['binding']] += 1
            if sum(counts.values()) + ref['same_name_staged'] + len(ref['no_same_name_build']) != ref['required']:
                raise ValueError('inconsistent accounting: ' + tag)
            results[tag] = {'rom': rom, 'staged_total': report['staged_total'],
                            'reference': ref['required'], 'reference_staged': ref['same_name_staged'],
                            'missing': ref['no_same_name_build'], 'binding_counts': dict(counts),
                            'internal_table_counts': dict(internal),
                            'built_not_staged': rows}
            if 'os4_system' in report:
                results[tag]['os4_system'] = report['os4_system']
    return {'release': verified['release'], 'profiles': results, 'hardware_verified': False,
            'scope': 'OF aliases and non-exported tables are independent evidence. Do not sum the two counts.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('kernel-out', 'module-stage', 'stages', 'devicetrees', 'dt-images'):
        parser.add_argument('--' + key, required=True, type=Path)
    parser.add_argument('--os4-connectivity-reference', type=Path,
                        help='OS4 system_dlkm module directory when OS4 stages include connectivity')
    args = parser.parse_args()
    sys.path.insert(0, str(args.devicetrees / 'tools'))
    kout = args.kernel_out.resolve()
    verified = verify(kout, args.module_stage.resolve())
    result = inspect(Path(__file__).resolve().parents[1], args.stages, indexes(args.dt_images),
                     verified, kout / 'modules.builtin', args.os4_connectivity_reference)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
