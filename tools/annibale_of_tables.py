# SPDX-License-Identifier: GPL-2.0-only
"""Find possible non-exported OF tables in verified, unstripped ARM64 modules.

Use the object symbol's extent, not a substring search through arbitrary
strings. Matches may be for a parent or child looked up by the driver. They
do not establish registration, probe, ownership or whether to load a module.
"""
import re
import struct

from verify_annibale_modules import sections

# Linux include/linux/mod_devicetable.h, struct of_device_id on ARM64.
OF_ID = struct.Struct('<32s32s128s8s')
SYMBOL = struct.Struct('<IBBHQQ')


def compatible_rows(data):
    """Only complete arrays of compatible-only rows with a zero sentinel."""
    if len(data) < 2 * OF_ID.size or len(data) % OF_ID.size or any(data[-OF_ID.size:]):
        return set()
    result = set()
    for name, kind, compat, _ in OF_ID.iter_unpack(data[:-OF_ID.size]):
        text, nul, pad = compat.partition(b'\0')
        if (any(name) or any(kind) or not nul or any(pad)
                or not re.fullmatch(rb'[A-Za-z0-9_.+@,#/-]+', text)):
            return set()
        result.add(text.decode('ascii'))
    return result


def table_symbols(parts):
    """Match allocated constant arrays. Skip sections with no object symbols."""
    raw = parts.get('.symtab', b'')
    names = parts.get('.strtab', b'')
    if not raw or len(raw) % SYMBOL.size or not names:
        raise ValueError('unavailable ELF object symbols')
    # sections() retains original ELF order except for the leading NULL header.
    order = (None, *parts)
    found = {}
    for index, info, _, section, offset, size in SYMBOL.iter_unpack(raw):
        if (info & 15) != 1 or not 0 < section < len(order) or size < 2 * OF_ID.size or size % OF_ID.size:
            continue
        key = order[section]
        if key != '.rodata' and not key.startswith(('.rodata.', '.data.rel.ro')):
            continue
        data = parts[key]
        end = names.find(b'\0', index)
        if end < 0 or offset + size > len(data):
            raise ValueError('malformed ELF table symbol')
        values = compatible_rows(data[offset:offset + size])
        if values and end > index:
            symbol = names[index:end].decode('ascii')
            for compat in values:
                found.setdefault(compat, set()).add(symbol)
    return {k: sorted(v) for k, v in sorted(found.items())}


def internal_matches(path, exported):
    return {k: v for k, v in table_symbols(sections(path)).items() if k not in exported}
