# SPDX-License-Identifier: GPL-2.0-only
"""Read the selected Annibale DT containers and their qualification records."""
import hashlib

from annibale_ramdisk import require

# BOARD_DTBOIMG_PARTITION_SIZE in xiaomi-annibale/android_device_xiaomi_annibale
# at 1ed1eccfa3f68e1ec440b7f5e87ac97dc89475fe. AVB signing is a later step.
DTBO_PARTITION_SIZE = 25165824


def read_profile(root, report, family, mode):
    # These parsers come from the caller's paired SM8750 devicetree checkout.
    from build_annibale_dt_images import parse_bases, parse_table, selection_matrix

    profile = family + '-' + mode
    dtb = (root / 'dtb.img').read_bytes()
    dtbo_path = root / profile / 'dtbo.img'
    require(0 < dtbo_path.stat().st_size <= DTBO_PARTITION_SIZE,
            'native DTBO exceeds the Annibale partition or is empty: ' + profile)
    dtbo = dtbo_path.read_bytes()
    selected = report['profiles'][profile]
    require(report['status'] == 'passed' and
            hashlib.sha256(dtb).hexdigest() == report['dtb_sha256'] and
            hashlib.sha256(dtbo).hexdigest() == selected['dtbo_sha256'], 'stale DT container: ' + profile)
    bases = parse_bases(dtb)
    overlays = parse_table(dtbo)
    matrix = selection_matrix(overlays)
    require(list(bases) == report['base_order'] and len(overlays) == selected['entries'] and
            matrix == selected['selection'], 'DT qualification disagrees with image selectors: ' + profile)
    rows = [r for r in report['compositions'] if r['family'] == family and r['display_mode'] == mode]
    require(len(rows) == len(bases) and {r['base'] for r in rows} == set(bases),
            'missing or duplicate merged-DTB record: ' + profile)
    for r in rows:
        require(r['entry'] == matrix[r['base']], 'merged-DTB record selects the wrong overlay: ' + profile)
    return dtb, dtbo, {r['base']: r['sha256'] for r in rows}
