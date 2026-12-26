#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check linked ARM64 modules against this build's real symbol providers.

This verifies same-build symbol CRCs/dependencies, not Android KMI allowlists,
stock-module compatibility, trusted signatures, driver probe or hardware.
"""
import argparse
from contextlib import contextmanager
import mmap
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
from pathlib import Path
import struct


@contextmanager
def elf_data(path):
    # Unstripped WLAN modules can contain hundreds of MiB of DWARF. Avoid
    # copying the entire object in each worker to read a few metadata sections.
    with path.open('rb') as stream:
        if stream.seek(0, 2) < 64:
            raise ValueError(f'{path}: truncated ELF header')
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            yield data


def sections(path, wanted=None):
    with elf_data(path) as data:
        return read_sections(path, data, wanted)


def read_sections(path, data, wanted=None):
    """Validate every section even when only some payloads are requested."""
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01':
        raise ValueError(f'{path}: expected little-endian ELF64')
    header = struct.unpack_from('<16sHHIQQQIHHHHHH', data)
    if header[1] != 1 or header[2] != 183:
        raise ValueError(f'{path}: expected ARM64 relocatable module')
    offset, size, count, names_index = header[6], header[11], header[12], header[13]
    if size != 64 or not count or names_index >= count or offset + size * count > len(data):
        raise ValueError(f'{path}: invalid section table')
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, offset + i * size)
               for i in range(count)]

    for h in headers:
        if h[1] != 8 and h[4] + h[5] > len(data):
            raise ValueError(f'{path}: section exceeds file')

    def contents(h):
        # SHT_NOBITS has no bytes in the file.
        return b'' if h[1] == 8 else data[h[4]:h[4] + h[5]]

    names = contents(headers[names_index])
    seen = set()
    result = {}
    for h in headers:
        if h[0] >= len(names) or names.find(b'\0', h[0]) < 0:
            raise ValueError(f'{path}: invalid section name')
        name = names[h[0]:names.index(b'\0', h[0])].decode('ascii')
        if name:
            if name in seen:
                raise ValueError(f'{path}: duplicate section {name}')
            seen.add(name)
            if wanted is None or name in wanted:
                result[name] = contents(h)
    return result


def module_info(path):
    parts = sections(path, {'.modinfo', '__versions'})
    info = {}
    for item in parts.get('.modinfo', b'').split(b'\0'):
        if b'=' in item:
            key, value = item.decode().split('=', 1)
            info.setdefault(key, []).append(value)
    for key in ('name', 'vermagic', 'depends'):
        if len(info.get(key, [])) != 1:
            raise ValueError(f'{path}: missing/ambiguous {key}')
    versions = parts.get('__versions', b'')
    if not versions or len(versions) % 64:
        raise ValueError(f'{path}: missing/invalid modversion records')
    imports = {}
    for pos in range(0, len(versions), 64):
        crc, name = struct.unpack_from('<Q56s', versions, pos)
        if b'\0' not in name:
            raise ValueError(f'{path}: unterminated modversion name')
        name = name.split(b'\0', 1)[0].decode('ascii')
        if not name or name in imports:
            raise ValueError(f'{path}: empty/duplicate modversion name')
        imports[name] = crc
    if 'module_layout' not in imports:
        raise ValueError(f'{path}: module_layout version absent')
    return info, imports


def read_symvers(paths):
    symbols = {}
    for path in paths:
        for line in path.read_text().splitlines():
            fields = line.split()
            if len(fields) < 4:
                raise ValueError(f'{path}: malformed symvers line')
            crc, name, provider = int(fields[0], 16), fields[1], fields[2]
            if name in symbols and symbols[name] != (crc, provider):
                raise ValueError(f'duplicate symbol provider: {name}')
            symbols[name] = (crc, provider)
    return symbols


def verify(kernel_out, module_stage=None):
    config = (kernel_out / '.config').read_text().splitlines()
    if 'CONFIG_MODVERSIONS=y' not in config:
        raise ValueError('this verifier requires CONFIG_MODVERSIONS=y')
    release = (kernel_out / 'include/config/kernel.release').read_text().strip()
    roots = (kernel_out, module_stage) if module_stage is not None else (kernel_out,)
    symbols = read_symvers([root / 'Module.symvers' for root in roots])
    # modules.order is authoritative: do not pick up obsolete .ko files in caches.
    paths = []
    for root in roots:
        order = (root / 'modules.order').read_text().splitlines()
        if not order:
            raise ValueError(f'{root}: empty modules.order')
        for entry in order:
            p = Path(entry)
            p = p if p.is_absolute() else root / p
            p = p.with_suffix('.ko').resolve()
            if not p.is_relative_to(root.resolve()) or not p.is_file():
                raise ValueError(f'ordered module missing/outside build: {p}')
            if p in paths:
                raise ValueError(f'duplicate module in modules.order: {p}')
            paths.append(p)
    modules = {}
    vermagics = set()
    for p in paths:
        info, imports = module_info(p)
        if 'CONFIG_DEBUG_INFO_BTF_MODULES=y' in config and not sections(p, {'.BTF'}).get('.BTF'):
            raise ValueError(f'{p}: required module BTF is missing')
        # Linux module-name matching treats '-' and '_' as equivalent.
        name, vermagic = info['name'][0].replace('-', '_'), info['vermagic'][0]
        if name in modules:
            raise ValueError(f'duplicate module name: {name}')
        if vermagic.split()[0] != release:
            raise ValueError(f'{name}: wrong release {vermagic}')
        vermagics.add(vermagic)
        depends = [n.replace('-', '_') for n in info['depends'][0].split(',') if n]
        depends_set = set(depends)
        for symbol, crc in imports.items():
            entry = symbols.get(symbol)
            if entry is None or entry[0] != crc:
                raise ValueError(f'{name}: missing or mismatched CRC for {symbol}')
            # modpost writes the basename of each non-vmlinux owner into
            # .modinfo depends. A matching CRC alone cannot load its provider.
            owner = entry[1]
            if owner != 'vmlinux' and Path(owner).name.replace('-', '_') not in depends_set:
                raise ValueError(f'{name}: {symbol} requires {owner}, absent from depends')
        with p.open('rb') as f:
            digest = hashlib.file_digest(f, 'sha256').hexdigest()
        modules[name] = {'path': str(p), 'sha256': digest, 'versioned_imports': len(imports),
                         'depends': depends,
                         'softdep': info.get('softdep', []),
                         'firmware': info.get('firmware', [])}
    if len(vermagics) != 1:
        raise ValueError('modules disagree on vermagic flags')
    for name, module in modules.items():
        missing = set(module['depends']) - modules.keys()
        if missing:
            raise ValueError(f'{name}: unresolved module dependencies {sorted(missing)}')
    try:
        dependency_order = list(TopologicalSorter(
            {name: tuple(module['depends']) for name, module in modules.items()}
        ).static_order())
    except CycleError as error:
        raise ValueError('cyclic module dependencies: ' + ' -> '.join(error.args[1])) from error
    return {'release': release, 'vermagic': next(iter(vermagics)),
            'kernel_module_count': sum(p.is_relative_to(kernel_out.resolve()) for p in paths),
            'external_module_count': (sum(p.is_relative_to(module_stage.resolve()) for p in paths)
                                      if module_stage is not None else 0),
            'modules': modules,
            'dependency_order': dependency_order,
            'dependency_order_scope': 'Hard dependencies only; not a device modules.load list, softdep policy or probe ordering',
            'scope': 'same-build ARM64 ELF, modversions, vermagic and acyclic hard dependency graph only'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel-out', type=Path, required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--module-stage', type=Path)
    selection.add_argument('--kernel-only', action='store_true',
                           help='Check only the authoritative in-tree modules.order')
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    try:
        report = verify(args.kernel_out.resolve(),
                        args.module_stage.resolve() if args.module_stage else None)
    except (ValueError, OSError, UnicodeError, struct.error) as error:
        parser.exit(1, f'FAIL: {error}\n')
    args.report.write_text(json.dumps(report, indent=2) + '\n')
    print(f'PASS: {report["kernel_module_count"]} kernel and '
          f'{report["external_module_count"]} external modules; '
          'ARM64, symbol CRCs, vermagic and dependencies')


if __name__ == '__main__':
    main()
