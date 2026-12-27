#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Reconcile the pinned OS4 system list in an isolated depmod tree.

The full reference inventory is never turned into a boot list. The two early
providers are checked at their real first-stage positions. Keep the resulting
JSON outside all boot image, module, kernel and source directories.
"""
import argparse
from graphlib import TopologicalSorter
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from annibale_system_dlkm import COMMON, EARLY, NETWORK, require
from audit_annibale_oss_stage import audit
from check_annibale_rom_paths import check_build_inputs, digest
from stage_annibale_android import runtime_path, validate_dep
from verify_annibale_modules import verify


def order_inventory(records, modules):
    expected = COMMON | EARLY | NETWORK.keys()
    require({n for n, r in records.items() if r['installed']} == expected, 'selection mismatch')
    graph = {}
    for name, record in records.items():
        expected_owner = ('vendor_boot' if name in EARLY else 'system_dlkm') if name in expected else None
        require(record['installed'] == expected_owner, 'misplaced ' + name)
        entry = modules[name]
        deps = set(entry['depends'])
        require(not entry['softdep'] and len(deps) == len(entry['depends'])
                and deps <= records.keys(), 'unexpected provider: ' + name)
        if name in EARLY:
            require(deps <= EARLY, 'first-stage inversion')
        graph[name] = sorted(deps)
    ordered = list(TopologicalSorter(graph).static_order())
    return [n for n in ordered if n not in EARLY]


def trial(kout, depmod, report, verified):
    records = report['details']
    modules = verified['modules']
    ordered = order_inventory(records, modules)
    with tempfile.TemporaryDirectory(prefix='annibale-system-') as tmp:
        root = Path(tmp) / 'lib/modules/0.0'
        entries = []
        for name in ordered:
            src = Path(modules[name]['path'])
            require(src.resolve().is_relative_to(kout) and not src.is_symlink()
                    and src.stem.replace('-', '_') == name, 'wrong source: ' + name)
            entry = dict(name=name, partition='system_dlkm', source=str(src))
            path = root / runtime_path(entry).lstrip('/')
            path.parent.mkdir(parents=True, exist_ok=True)
            require(not path.exists(), 'duplicate name: ' + name)
            shutil.copyfile(src, path)
            require(digest(path) == modules[name]['sha256'], 'changed module: ' + name)
            entries.append(entry)
        for file in ('modules.builtin', 'modules.builtin.modinfo'):
            if file == 'modules.builtin' or (kout / file).exists():
                shutil.copyfile(kout / file, root / file)
        (root / 'modules.order').write_text(''.join(runtime_path(e).lstrip('/') + '\n' for e in entries))
        conf = Path(tmp) / 'empty.conf'
        conf.write_text('')
        run = subprocess.run([str(depmod), '-C', str(conf), '-b', tmp, '0.0'],
                             capture_output=True, text=True, check=True)
        require(not run.stderr.strip(), 'depmod warnings: ' + run.stderr)
        dep = re.sub(r'([^:\s]*lib/modules/[^:\s]+)', r'/\1', (root / 'modules.dep').read_text())
        checked = validate_dep(dep, entries, verified, EARLY)
        return {**checked, 'early': sorted(EARLY),
                'unselected': sorted(n for n in ordered if not records[n]['installed']),
                'source_bytes': sum(Path(e['source']).stat().st_size for e in entries),
                'depmod_sha256': digest(depmod), 'normal_plan_changed': False,
                'loaded': False, 'flashable': False}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel-out', 'module-stage', 'stage', 'system-reference', 'depmod'):
        ap.add_argument('--' + name, type=Path, required=True)
    args = ap.parse_args()
    k, m = args.kernel_out.resolve(), args.module_stage.resolve()
    check_build_inputs(k, m)
    verified = verify(k, m)
    require(json.loads((m / 'verification.json').read_bytes()) == verified, 'build inventory changed')
    result = audit(Path(__file__).resolve().parents[1], args.stage, verified, k / 'modules.builtin',
                   True, system_reference=args.system_reference)
    print(json.dumps({'release': verified['release'], 'family': result['audio_variant'],
                      'os4_system': result['os4_system'],
                      'inventory_trial': trial(k, args.depmod, result['os4_system'], verified)}, indent=2))


if __name__ == '__main__':
    main()
