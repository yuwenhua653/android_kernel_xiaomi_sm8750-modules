#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare pinned MiTEE sources and check the linked ABI. The standalone CLI is disposable.

Supply the ported/mitee_dlkm directory from klarnet2009/dada-closed-modules
at the revision below. Only the pinned top-level C sources and headers are
read. Kbuild and the symbol providers come from this Annibale configuration.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from audit_annibale_stock import exports
from verify_annibale_modules import module_info, verify

GROUP = 'xiaomi/mitee/annibale'
REPOSITORY = 'https://github.com/klarnet2009/dada-closed-modules.git'
SUBDIR = 'ported/mitee_dlkm'
REVISION = '3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e'
SOURCE_SHA256 = '9ea2726bd7b5f15af775dd07e5aa71c5b1cbe1bc7806f27a824f6bda2059506c'
REF_SHA = {
    'hyperos4': '47ea871b40128777a3a07f528028105bbb74dcb958144cca6ab52d6ff355d682',
    'aosp': '7251b6aac7893b0106b8478967b9ed74edd6f0a1f0c4e2ae414ef6b1055a91df',
}
PROVIDERS = {'minidump', 'secure_buffer', 'gh_rm_drv', 'gh_msgq', 'qcom_scm'}
EXPORTS = {'mitee_smc_notify_connect': 0xeb1d960e, 'mitee_smc_notify_signal': 0x85a30a9a,
           'mitee_smc_notify_data': 0x09a8d585}


def read_sources(root):
    files = {}
    for p in sorted(root.glob('*.[ch]')):
        if p.is_symlink() or not p.is_file():
            raise ValueError('only regular source files are accepted')
        files[p.name] = p.read_bytes()
    summary = ''.join(name + ' ' + hashlib.sha256(blob).hexdigest() + '\n'
                      for name, blob in files.items())
    if hashlib.sha256(summary.encode()).hexdigest() != SOURCE_SHA256:
        raise ValueError('MiTEE source set differs from the reviewed snapshot')
    return files


def prepare(files, stage):
    # Use the actual 6.6.144 bit operations. The two unused declarations are
    # diagnostics/config dependent. Keep normal kernel warning policy intact.
    changes = {
        'mitee_memlog.c': ('#include "xm_compat_6657.h"\n', ''),
        'call.c': ('static int metadata_to_msg_param(', 'static __maybe_unused int metadata_to_msg_param('),
        'core.c': ('struct optee *optee = get_optee_drv_state();\n\tu32 cnt = 0;\n\tint ret;',
                   'struct optee *optee = get_optee_drv_state();\n\tint ret;'),
        'tui_shm.c': ('unsigned long size = vma->vm_end - vma->vm_start;',
                      'unsigned long __maybe_unused size = vma->vm_end - vma->vm_start;'),
    }
    objects = []
    for name, blob in files.items():
        if name == 'xm_compat_6657.h':
            continue
        if name in changes:
            old, new = changes[name]
            if blob.count(old.encode()) != 1:
                raise ValueError(f'unexpected source context: {name}')
            blob = blob.replace(old.encode(), new.encode())
        if name.endswith('.c'):
            objects.append(name[:-2] + '.o')
        (stage / name).write_bytes(blob)
    (stage / 'Kbuild').write_text(
        'ccflags-y += -I$(src) -DCONFIG_XRING_OPTEE_SHM_NUM_PRIV_PAGES=1 '
        '-DCONFIG_XRING_OPTEE_BENCHMARK=1\nobj-m += mitee_dlkm.o\n'
        'mitee_dlkm-y := ' + ' '.join(objects) + '\n')


def validate_refs(args):
    for name, expected in REF_SHA.items():
        if hashlib.sha256(getattr(args, name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'wrong {name} MiTEE reference')


# Same 187 sorted symbol/CRC pairs from the two independently pinned references.
# This is a comparison after strict MODPOST, never an input to Kbuild.
PAIR_SHA256 = 'ac7c89daf07592bc5343a23ee18c5344a2f5bfbce2ee58aa8a3edf3164b1142a'


def check_pinned_pairs(imports, reference=None):
    # verify() has already checked every CRC against this build, including
    # the one optional compiler helper that is absent from both references.
    required = {sym: crc for sym, crc in imports.items() if sym != '__sw_hweight32'}
    if reference is not None and required != reference:
        raise ValueError('MiTEE reference import/CRC mismatch')
    encoded = json.dumps(required, sort_keys=True).encode()
    if len(required) != 187 or hashlib.sha256(encoded).hexdigest() != PAIR_SHA256:
        raise ValueError('MiTEE imported symbol/CRC digest mismatch')
    return {'matching_imports': len(required), 'matching_exports': len(EXPORTS),
            'additional_imports': sorted(imports.keys() - required.keys()),
            'reference_pairs_sha256': PAIR_SHA256}


def check_reference(path, imports):
    info, required = module_info(path)
    if info['name'] != ['mitee_dlkm'] or exports(path) != EXPORTS:
        raise ValueError('MiTEE reference mismatch')
    return check_pinned_pairs(imports, reference=required)


def joint_sources(root):
    """Generate a closed set of files, including the Kbuild we control."""
    with tempfile.TemporaryDirectory(prefix='annibale-prepare-') as tmp:
        stage = Path(tmp)
        prepare(read_sources(root), stage)
        return {GROUP + '/' + p.name: p.read_bytes() for p in sorted(stage.iterdir())}


def verify_joint(stage, report):
    """Re-read the actual joint modpost output, including its providers."""
    binary = stage / GROUP / 'mitee_dlkm.ko'
    item = report['modules'].get('mitee_dlkm', {})
    if (item.get('path') != str(binary) or binary.is_symlink() or
            binary.resolve() != binary or not binary.is_file()):
        raise ValueError('missing or misplaced joint MiTEE module')
    with binary.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    if item.get('sha256') != sha:
        raise ValueError('MiTEE module changed after verification')
    info, imports = module_info(binary)
    deps = {n.replace('-', '_') for n in info['depends'][0].split(',') if n}
    if (info['name'] != ['mitee_dlkm'] or info['vermagic'] != [report['vermagic']] or
            deps != PROVIDERS or set(item['depends']) != PROVIDERS or
            not PROVIDERS.issubset(report['modules']) or exports(binary) != EXPORTS):
        raise ValueError('unexpected joint MiTEE identity, providers or exports')
    pairs = check_pinned_pairs(imports)
    return {'release': report['release'], 'revision': REVISION, 'source_sha256': SOURCE_SHA256,
            'repository': REPOSITORY, 'subdir': SUBDIR, 'scope': 'joint modpost, build only',
            'module_sha256': sha, 'path': binary.relative_to(stage).as_posix(),
            'flash_ready': False, 'hardware_verified': False, 'providers': sorted(PROVIDERS),
            'imports': len(imports), 'mode': 'pairs', **{name: pairs for name in REF_SHA}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'kernel', 'kernel-out', 'report'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--pinned-pairs', action='store_true',
                        help='use the two reference ABI digests for public CI')
    parser.add_argument('--hyperos4', type=Path)
    parser.add_argument('--aosp', type=Path)
    parser.add_argument('--jobs', type=int, choices=range(1, 10), default=2)
    args = parser.parse_args()
    for key in ('KBUILD_MODPOST_WARN', 'KBUILD_MODPOST_NOFINAL', 'KBUILD_EXTRA_SYMBOLS',
                'KBUILD_MIXED_TREE', 'KBUILD_MODPOST_ALLOW_MISSING_NAMESPACE_IMPORTS'):
        if os.environ.get(key):
            parser.error('unset ' + key)
    if args.pinned_pairs:
        if args.hyperos4 or args.aosp:
            parser.error('select either the pinned pair digest or both original ELFs')
    else:
        if not (args.hyperos4 and args.aosp):
            parser.error('both reference ELFs are required')
        validate_refs(args)
    files = read_sources(args.source)
    out = args.kernel_out.resolve()
    with tempfile.TemporaryDirectory(prefix='annibale-mitee-') as tmp:
        stage = Path(tmp).resolve()
        prepare(files, stage)
        subprocess.run(['make', '-C', str(args.kernel.resolve()), f'O={out}', f'M={stage}',
                        'ARCH=arm64', 'LLVM=1', 'HOSTCC=gcc', f'-j{args.jobs}', 'modules'], check=True)
        result = verify(out, stage)
        binary = stage / 'mitee_dlkm.ko'
        item = result['modules']['mitee_dlkm']
        if (result['external_module_count'] != 1 or item['path'] != str(binary) or
                set(item['depends']) != PROVIDERS or exports(binary) != EXPORTS):
            raise ValueError('unexpected MiTEE provider or export set')
        _, imports = module_info(binary)
        report = {'release': result['release'], 'revision': REVISION, 'source_sha256': SOURCE_SHA256,
                  'scope': 'isolated compile and symbol comparison only', 'flash_ready': False,
                  'hardware_verified': False, 'providers': sorted(PROVIDERS), 'imports': len(imports),
                  'mode': 'pairs' if args.pinned_pairs else 'reference-elf'}
        for name in REF_SHA:
            report[name] = (check_pinned_pairs(imports) if args.pinned_pairs else
                            check_reference(getattr(args, name), imports))
    with args.report.open('x') as f:
        json.dump(report, f, sort_keys=True, indent=2)
        f.write('\n')
    print('Passed isolated MiTEE ABI checks. Temporary module removed.')


if __name__ == '__main__':
    main()
