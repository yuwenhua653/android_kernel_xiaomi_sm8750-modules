# SPDX-License-Identifier: GPL-2.0-only
"""Keep the optional recovery ramdisk and the pinned Android product in sync."""
import hashlib
from pathlib import Path

from annibale_ramdisk import require
from check_annibale_rom_paths import digest
from plan_annibale_modules import PARTITIONS, check_loadable_entries, module_name
from verify_annibale_modules import module_info


RAMDISK = 'vendor_boot/lib/modules'
RECOVERY_RC = 'rootdir/etc/init.recovery.qcom.rc'
CHARGER = 'rootdir/etc/charger_fw_fstab.qti'
# Also the exact /vendor/etc/charger_fstab.qti in the OS4.0.6.0 recovery ramdisk.
CHARGER_SHA256 = 'ea20ec5865dbfc2d877fcd7cc407f2eb58a1e7c89f3b9ed2389dc7f996dade33'
RECOVERY_AUDIO = ('q6_pdr_dlkm', 'q6_notifier_dlkm', 'snd_event_dlkm',
                  'gpr_dlkm', 'spf_core_dlkm', 'adsp_loader_dlkm')
TOUCH_MODULES = ('xiaomi_touch.ko', 'goodix_core.ko')
# The early index is shared. Only the recovery list requests goodix_core.
# The normal loader searches the vendor_dlkm index with its own options.
TOUCH_OPTIONS = 'options goodix_core recovery_coords=1\n'
CHARGER_MODULE = 'mca_business_charger_comp'
NO_BUCK_OPTIONS = f'options {CHARGER_MODULE} recovery_no_buck=1\n'
TOUCH_RC = 'rootdir/etc/init.annibale-recovery-touch.rc'


def recovery_touch(names):
    selected = tuple(n for n in names if n.replace('-', '_') in TOUCH_MODULES)
    require(not selected or selected == TOUCH_MODULES, 'incomplete or unordered recovery touch modules')
    return bool(selected)


def recovery_options(stage, names):
    """Limit the optional MCA polling change to a recovery-only copy.

    Older verified builds (through R78) have no such module parameter.
    Never pass unknown options to them. Never request it with a buck provider.
    """
    result = TOUCH_OPTIONS if recovery_touch(names) else ''
    if CHARGER_MODULE in {module_name(Path(n).stem) for n in names}:
        require(CHARGER_MODULE + '.ko' in names, 'unexpected recovery charger filename')
        info, _ = module_info(stage / RAMDISK / (CHARGER_MODULE + '.ko'))
        require(info.get('name') == [CHARGER_MODULE], 'wrong recovery charger provider')
        params = [p for p in info.get('parmtype', ()) if p.partition(':')[0] == 'recovery_no_buck']
        if params:
            require(params == ['recovery_no_buck:bool'], 'invalid recovery_no_buck parameter')
            require('mca_strategy_buckchg' not in {module_name(Path(n).stem) for n in names},
                    'recovery_no_buck conflicts with buck strategy')
            result += NO_BUCK_OPTIONS
    return result


def check_recovery_options(stage, names):
    root = stage / RAMDISK
    options = root / 'modules.options'
    expected = recovery_options(stage, names)
    if expected:
        require(not options.is_symlink() and options.is_file() and
                options.read_bytes() == expected.encode(), 'missing or conflicting recovery touch options or MCA options')
    else:
        require(not options.is_symlink() and not options.exists(), 'unexpected ramdisk options')
    if recovery_touch(names):
        info, _ = module_info(root / 'goodix_core.ko')
        params = [s for s in info.get('parmtype', ()) if s.partition(':')[0] == 'recovery_coords']
        require(info.get('name') == ['goodix_core'] and params == ['recovery_coords:bool'],
                'Goodix module lacks the recovery coordinate parameter')
    for part in ('vendor_dlkm', 'system_dlkm'):
        late = stage / part / 'lib/modules/modules.options'
        require(not late.is_symlink(), 'linked late module options')
        if late.exists():
            for line in late.read_text().splitlines():
                words = line.partition('#')[0].split()
                if len(words) >= 2:
                    # Match libmodprobe's CanonicalizeModulePath, including full paths.
                    name = module_name(Path(words[1]).name.removesuffix('.ko'))
                    require(name != 'goodix_core', 'Goodix options conflict with normal loading')
                    # This module exposes only the recovery flag. The kernel also
                    # accepts quoted arguments and hyphenated parameter names.
                    require(name != CHARGER_MODULE, 'MCA recovery options conflict with normal loading')


def recovery_modules(stage, entries, *, validation=None):
    """Return original basenames in first-stage recovery order, or () for normal only."""
    check_loadable_entries(entries)
    root = stage / RAMDISK
    # This handoff generates no charger list. The product's separate Make
    # variables may request only normal first-stage modules.
    charger = root / 'modules.load.charger'
    require(not charger.is_symlink() and not charger.exists(), 'unowned charger list in staged ramdisk')
    load = root / 'modules.load.recovery'
    if not load.exists() and not load.is_symlink():
        require(validation is None or 'recovery' not in validation, 'validated recovery module list missing')
        check_recovery_options(stage, ())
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
    require(CHARGER_MODULE + '.ko' not in early, 'recovery charger must not change normal first-stage loading')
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
    check_recovery_options(stage, names)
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
    files[RECOVERY_RC] = rc.replace(block, '# First stage loads the ADSP modules via modules.load.recovery.\n')
    files['device.mk'] = device
