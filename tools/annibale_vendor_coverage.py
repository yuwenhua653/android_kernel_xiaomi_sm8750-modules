# SPDX-License-Identifier: GPL-2.0-only
"""Compare independent vendor load lists without treating either ROM as a subset."""
import hashlib
import json
from pathlib import Path
import re

PARTITIONS = ('vendor_boot', 'vendor_dlkm')
ROMS = ('hyperos4', 'aosp')
REFERENCE = 'annibale-vendor-normal-names.json'
# Hash the sorted unique names with one LF per entry. The raw-list hashes live
# in the normal OSS policy. Neither includes system_dlkm or recovery here.
PINS = {'aosp': {'vendor_boot': (143, 'a8fe5a1df1f018e93c2bfa67bcbd31dbeda2c4377a63917b291d6b5ef5e760f8'),
          'vendor_dlkm': (384, '58802ff5432f3090f6879e67f186323c5de7706f0311bf72559d700e15e37a48')},
 'hyperos4': {'vendor_boot': (150, 'f714c9cac2412b5f299dd6c653bc4ab79220f185901ac23cf88808ef2ce694b0'),
              'vendor_dlkm': (385, 'f8759a52db13215fd38a307258fc05fca02805b8b1dd4bdb52aef724f3105dbe')}}


def name_digest(names):
    return hashlib.sha256(''.join(n + '\n' for n in sorted(names)).encode()).hexdigest()


def inventory_from_lists(directories, reference):
    """Read only the four original modules.load files, never the OEM binaries."""
    result = {}
    placement = reference['oss_placement']
    for partition in PARTITIONS:
        result[partition] = {}
        for rom in ROMS:
            source = directories[rom][partition] / 'modules.load'
            raw = source.read_bytes()
            if rom == 'hyperos4':
                expected = reference['stock_load_sha256'][partition]
            else:
                expected = placement[f'modules/{partition}/modules.load']
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError(f'unknown {rom} {partition} modules.load')
            names = {Path(row).stem.replace('-', '_') for row in raw.decode().splitlines()}
            result[partition][rom] = names
    inventory = {}
    for part, sets in result.items():
        shared = sets['hyperos4'] & sets['aosp']
        inventory[part] = {'shared': sorted(shared)}
        for rom in ROMS:
            inventory[part][rom] = sorted(sets[rom] - shared)
    verify_inventory(inventory)
    return inventory


def verify_inventory(data):
    if not isinstance(data, dict) or set(data) != set(PARTITIONS):
        raise ValueError('unexpected vendor inventory layout')
    required = {rom: {} for rom in ROMS}
    seen = set()
    for part in PARTITIONS:
        groups = data[part]
        if not isinstance(groups, dict) or set(groups) != {'shared', *ROMS}:
            raise ValueError(f'unexpected group layout in {part}')
        for group in groups.values():
            if (not isinstance(group, list) or
                    not all(isinstance(n, str) and re.fullmatch(r'[A-Za-z0-9_]+', n) for n in group)
                    or sorted(set(group)) != group or seen.intersection(group)):
                raise ValueError(f'invalid or overlapping vendor module names in {part}')
            seen.update(group)
        for rom in ROMS:
            names = set(groups['shared'] + groups[rom])
            if (len(names), name_digest(names)) != PINS[rom][part]:
                raise ValueError(f'{rom} {part} vendor inventory drift')
            required[rom][part] = names
    return required


def compare_vendor_names(inventory, valid):
    required = verify_inventory(inventory)
    missing = {}
    report = {'scope': 'normal vendor_boot and vendor_dlkm names only',
              'flash_ready': False}
    for rom in ROMS:
        missing[rom] = set()
        item = {}
        for part, names in required[rom].items():
            absent = names - valid
            missing[rom].update(absent)
            item[part] = {'required': len(names), 'matched': len(names) - len(absent),
                          'missing': sorted(absent)}
        report[rom] = item
    os4, aosp = missing['hyperos4'], missing['aosp']
    report.update(shared_missing=sorted(os4 & aosp),
                  hyperos4_only_missing=sorted(os4 - aosp),
                  aosp_only_missing=sorted(aosp - os4),
                  union_missing=sorted(os4 | aosp))
    return report


def main():
    import argparse
    from prepare_annibale_oss_policy import extend
    parser = argparse.ArgumentParser(description=__doc__)
    for rom in ROMS:
        for part in PARTITIONS:
            parser.add_argument('--' + rom + '-' + part.replace('_', '-'), type=Path, required=True)
    args = vars(parser.parse_args())
    root = Path(__file__).resolve().parents[1]
    doc = root / 'Documentation/xiaomi/annibale-spu-tfa-partitions.json'
    reference = extend(json.loads(doc.read_text()))['reference']
    directories = {rom: {part: args[rom + '_' + part] for part in PARTITIONS} for rom in ROMS}
    actual = inventory_from_lists(directories, reference)
    if actual != json.loads((root / 'configs' / REFERENCE).read_text()):
        raise ValueError('vendor inventory differs from the four reviewed load lists')
    print('Verified both vendor inventories against four pinned modules.load files.')


if __name__ == '__main__':
    main()
