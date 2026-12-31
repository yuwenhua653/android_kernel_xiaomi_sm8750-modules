# SPDX-License-Identifier: GPL-2.0-only
"""Keep the optional recovery ramdisk and the pinned Android product in sync."""
import hashlib
from pathlib import Path

from annibale_ramdisk import require
from check_annibale_rom_paths import digest
from plan_annibale_modules import PARTITIONS, module_name


RAMDISK = 'vendor_boot/lib/modules'
RECOVERY_RC = 'rootdir/etc/init.recovery.qcom.rc'
CHARGER = 'rootdir/etc/charger_fw_fstab.qti'
# Also the exact /vendor/etc/charger_fstab.qti in the OS4.0.6.0 recovery ramdisk.
CHARGER_SHA256 = 'ea20ec5865dbfc2d877fcd7cc407f2eb58a1e7c89f3b9ed2389dc7f996dade33'
RECOVERY_AUDIO = ('q6_pdr_dlkm', 'q6_notifier_dlkm', 'snd_event_dlkm',
                  'gpr_dlkm', 'spf_core_dlkm', 'adsp_loader_dlkm')
TOUCH_MODULES = ('xiaomi_touch.ko', 'goodix_core.ko')
TOUCH_NODE = '/sys/devices/virtual/touch/touch_dev/enable_touch_raw'
TOUCH_RC = 'rootdir/etc/init.annibale-recovery-touch.rc'


def recovery_touch(names):
    selected = tuple(n for n in names if n.replace('-', '_') in TOUCH_MODULES)
    require(not selected or selected == TOUCH_MODULES, 'incomplete or unordered recovery touch modules')
    return bool(selected)


def recovery_modules(stage, entries, *, validation=None):
    """Return original basenames in first-stage recovery order, or () for normal only."""
    root = stage / RAMDISK
    load = root / 'modules.load.recovery'
    if not load.exists() and not load.is_symlink():
        require(validation is None or 'recovery' not in validation, 'validated recovery module list missing')
        return ()
    normal = root / 'modules.load'
    require(all(p.is_file() and not p.is_symlink() for p in (normal, load)),
            'missing or linked ramdisk module list')
    owners, early, seen = {}, [], set()
    for entry in entries:
        dest = entry['destination']
        part, name = entry['partition'], Path(dest).name
        require(part in PARTITIONS and dest == f'{part}/lib/modules/{name}' and name.endswith('.ko'),
                'invalid staged module destination')
        key = module_name(name[:-3])
        require(key not in seen and key == entry.get('name', key), 'ambiguous staged module name')
        seen.add(key)
        owners[name] = entry
        if part == 'vendor_boot':
            early.append(name)
    require(early and normal.read_bytes() == ''.join(n + '\n' for n in early).encode(),
            'normal ramdisk load order differs from the plan')
    raw = load.read_bytes()
    names = tuple(raw.decode('ascii').splitlines())
    require(len(names) == len(set(names)) and set(early) < set(names) <= owners.keys() and
            raw == ''.join(n + '\n' for n in names).encode(), 'invalid recovery module list')
    require(names[:len(early)] == tuple(early), 'recovery list does not start with the normal load order')
    require(all(owners[n]['partition'] == 'vendor_dlkm' for n in names[len(early):]),
            'recovery copies must come from vendor_dlkm')
    require(not recovery_touch(early), 'recovery touch must not change normal first-stage loading')
    touch = recovery_touch(names)
    if validation is not None:
        report = validation.get('recovery')
        require(isinstance(report, dict) and report.get('module_count') == len(names) and
                report.get('modules_load_sha256') == hashlib.sha256(raw).hexdigest(),
                'recovery module list differs from stage validation')
        require(report.get('touch') is touch, 'recovery touch flag and modules disagree')
    require({p.name for p in root.glob('*.ko')} == set(names), 'recovery module file set differs')
    for name in names:
        entry = owners[name]
        source, copy = stage / entry['destination'], root / name
        require(all(p.is_file() and not p.is_symlink() for p in (source, copy)),
                'missing or linked recovery module: ' + name)
        if source != copy or 'installed_sha256' in entry:
            expected = digest(source)
            require(expected == entry.get('installed_sha256', expected) and
                    (source == copy or digest(copy) == expected), 'different recovery module: ' + name)
    return names


def convert_recovery(files, names):
    """Move only the six reviewed insmods into first_stage_init's recovery list."""
    require({name + '.ko' for name in RECOVERY_AUDIO} <= set(names),
            'recovery module list lacks an early-init audio provider')
    rc = files[RECOVERY_RC]
    block = 'on early-init\n' + ''.join(
        f'    insmod /vendor/lib/modules/{name}.ko\n' for name in RECOVERY_AUDIO) + '\n'
    require(rc.count(block + 'on init\n') == 1 and rc.count('insmod ') == len(RECOVERY_AUDIO),
            'recovery early-init module owner changed')
    require(rc.splitlines().count('    mount_all /vendor/etc/charger_fstab.qti --early') == 1,
            'recovery charger mount changed')
    device = files['device.mk']
    require(device.count('init.recovery.qcom.rc') == 1 and 'charger_fstab.qti' not in device,
            'recovery init or charger copy owner changed')
    device += (
        '\n# The recovery ramdisk needs its own read-only modem firmware fstab.\n'
        f'PRODUCT_COPY_FILES += $(LOCAL_PATH)/{CHARGER}:$(TARGET_COPY_OUT_RECOVERY)/root/vendor/etc/charger_fstab.qti\n')
    if recovery_touch(names):
        require(TOUCH_RC not in files and Path(TOUCH_RC).name not in device and
                not any(line.split()[:1] == ['write'] and 'enable_touch_raw' in line.partition('#')[0]
                        for path, text in files.items() if path.endswith('.rc') for line in text.splitlines()),
                'existing recovery touch owner')
        # The reference init.recovery.qcom.rc is a system rc. Android init
        # dispatches vendor rc wait/write via vendor_init. Keep this file out
        # of normal /vendor, and run after recovery's firmware mount triggers.
        files[TOUCH_RC] = (
            '# SPDX-License-Identifier: Apache-2.0\n'
            '# Recovery only. Request coordinates without the normal THP userspace.\n'
            'on boot\n'
            f'    wait {TOUCH_NODE} 2\n'
            f'    write {TOUCH_NODE} 0\n')
        device += (f'PRODUCT_COPY_FILES += $(LOCAL_PATH)/{TOUCH_RC}:'
                   f'$(TARGET_COPY_OUT_RECOVERY)/root/vendor/etc/init/{Path(TOUCH_RC).name}\n')
    files[RECOVERY_RC] = rc.replace(block, '# First stage loads the ADSP modules via modules.load.recovery.\n')
    files['device.mk'] = device
