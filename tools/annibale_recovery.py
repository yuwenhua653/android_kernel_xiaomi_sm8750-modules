# SPDX-License-Identifier: GPL-2.0-only
"""Optional recovery list from the verified annibale normal boot plan."""
from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import shutil

from annibale_ramdisk import require
from annibale_recovery_handoff import RAMDISK, RECOVERY_AUDIO, recovery_modules, recovery_options
from plan_annibale_modules import PARTITIONS, check_loadable_entries, module_name, softdeps
from prepare_annibale_oss_policy import PROFILE


# recovery init uses a600000.ssusb, panel0-backlight, the boot device, modem
# firmware via VFAT, boot_adsp/ssr and the battery power supply. Include the
# PMIC GPIO and eUSB2 repeater even if no symbol connects them to consumers.
BASE = (
    'ufs_qcom', 'ufshcd_crypto_qti', 'qcom_ice', 'phy_qcom_ufs_qmp_v4_sun',
    'msm_drm', 'panel_event_notifier', 'dispcc_sun', 'pinctrl_spmi_gpio',
    'pm8941_pwrkey', 'qcom_pon', 'leds_qcom_lpg', 'qti_amoled_ecm',
    'dwc3_msm', 'phy_msm_ssusb_qmp', 'phy_msm_snps_eusb2', 'phy_msm_m31_eusb2',
    'repeater_qti_pmic_eusb2', 'ucsi_qti_glink', 'qti_pmic_glink',
    'qcom_q6v5_pas', 'qcom_glink_smem', 'qrtr_smd', 'qti_glink_adc',
    'bq27z561', 'mca_business_battery_comp', 'mca_business_charger_comp',
    'mca_qcom_subpmic_proxy', 'mca_strategy_fg_comp',
    'mca_vbat_ovp_monitor', 'mca_ibat_ocp_monitor', 'mca_connector_antiburn', 'bcl_soc',
) + RECOVERY_AUDIO
TOUCH = ('xiaomi_touch', 'goodix_core')
# These strategies can program charging hardware. They are not dependencies
# of the UI, and the charge pump on this handset has not been identified.
# Both strategy clients poll once a second if the above providers are
# absent. Keep them together with their providers in the normal plan.
DEFERRED = {'sc8581', 'sc8581_sy6541', 'mca_ut_test', 'mca_strategy_quickchg',
            'mca_strategy_buckchg', 'mca_basic_wireless', 'mca_quick_wireless',
            'mca_charger_thermal', 'mca_buckchg_jeita'}
BUILTIN = ('USB_DWC3', 'USB_DWC3_DUAL_ROLE', 'USB_GADGET', 'USB_F_FS',
           'USB_CONFIGFS', 'USB_CONFIGFS_F_FS', 'KEYBOARD_GPIO', 'INPUT_EVDEV',
           'SCSI_UFSHCD', 'SCSI_UFS_CRYPTO', 'POWER_SUPPLY', 'REGULATOR_FIXED_VOLTAGE',
           'USB_LIBCOMPOSITE', 'USB_ROLE_SWITCH', 'TYPEC', 'DRM', 'DRM_PANEL',
           'PWM', 'BACKLIGHT_CLASS_DEVICE', 'THERMAL', 'QCOM_GENI_SE', 'I2C', 'SPMI',
           'PINCTRL', 'GPIOLIB', 'FW_LOADER', 'FAT_FS', 'VFAT_FS', 'NLS_CODEPAGE_437', 'NLS_ISO8859_1')


# Original vendor_boot on OS4.0.6.0.XPKCNXM and community kernel reference df318c6b1c81.
# Trust the original bytes. Count duplicate requests once, without changing the reference.
REFERENCES = {
    '03d399668d28bc96b415aca3dd2f607d70902396c1fe93246d06bf31f439750d': 'hyperos4',
    '94bcf50a8548f50c8ada0b763e2f10eefe56c1f854bdc8305729d961f82e8b57': 'aosp',
}


def compare_reference(raw, selected, built):
    rom = REFERENCES.get(hashlib.sha256(raw).hexdigest())
    require(rom is not None, 'unreviewed recovery reference')
    lines = raw.decode('ascii').splitlines()
    counts = Counter(module_name(Path(line).stem) for line in lines)
    reference = set(counts)
    require(selected and selected <= built, 'missing or unbuilt recovery profile')
    return {'reference': rom, 'lines': len(lines), 'unique': len(reference),
            'duplicates': sorted(n for n, count in counts.items() if count > 1),
            'same_name_built': len(reference & built), 'same_name_staged': len(reference & selected),
            'built_not_staged': sorted((reference & built) - selected),
            'no_same_name_build': sorted(reference - built),
            'outside_recovery_reference': sorted(selected - reference)}


def check_config(config, touch):
    lines = set(config.splitlines())
    for name in BUILTIN + (('SPI', 'SPI_MASTER', 'INPUT_TOUCHSCREEN') if touch else ()):
        require('CONFIG_' + name + '=y' in lines, 'missing built-in recovery support: ' + name)


def closure(plan, roots):
    """Filter the existing topological order, following requests in both load directions."""
    early = plan['partitions']['vendor_boot']
    ordered = [e['name'] for e in plan['entries']]
    rank = {name: i for i, name in enumerate(ordered)}
    require(early and len(rank) == len(ordered) and
            ordered == [n for p in PARTITIONS for n in plan['partitions'][p]],
            'invalid normal plan order')
    need = defaultdict(set)
    for edge in plan['ordering_edges']:
        a, b, kind = edge['before'], edge['after'], edge['kind']
        require(kind in ('hard', 'board', 'soft-pre', 'soft-post') and
                a in rank and b in rank and rank[a] < rank[b], 'invalid recovery dependency edge')
        if kind == 'soft-post':
            need[a].add(b)
        else:
            need[b].add(a)
    selected = set()
    pending = list(early) + list(roots)
    while pending:
        name = pending.pop()
        require(name in rank, 'missing recovery provider: ' + name)
        if name not in selected:
            selected.add(name)
            pending.extend(need[name])
    require(not selected.intersection(plan['partitions']['system_dlkm']),
            'recovery would depend on system_dlkm')
    return [e for e in plan['entries'] if e['name'] in selected]


def selection(plan, touch):
    require(plan.get('oss_profile') == PROFILE and type(touch) is bool, 'expected an OSS recovery plan')
    check_loadable_entries(plan['entries'])
    entries = closure(plan, BASE + (TOUCH if touch else ()))
    names = [e['name'] for e in entries]
    require(not DEFERRED.intersection(names),
            'unreviewed recovery charging driver')
    require(touch or not set(TOUCH).intersection(names), 'unexpected recovery touch dependency')
    normal_count = len(plan['partitions']['vendor_boot'])
    copies = []
    for i, e in enumerate(entries):
        file = Path(e['destination']).name
        part = 'vendor_boot' if i < normal_count else 'vendor_dlkm'
        require(e['partition'] == part and e['destination'] == f'{part}/lib/modules/{file}'
                and file.endswith('.ko') and module_name(file[:-3]) == e['name'],
                'wrong recovery module source: ' + e['name'])
        if i >= normal_count:
            copies.append(dict(e, partition='vendor_boot', destination=f'{RAMDISK}/{file}'))
    data = ''.join(Path(e['destination']).name + '\n' for e in entries).encode('ascii')
    return copies, data, {'module_count': len(names), 'added': names[normal_count:],
                          'modules_load_sha256': hashlib.sha256(data).hexdigest(),
                          'touch': touch, 'boot_verified': False, 'charging_qualified': False}


def install(root, plan, touch):
    copies, data, record = selection(plan, touch)
    for e in copies:
        target = root / e['destination']
        require(not target.exists() and not target.is_symlink(), 'duplicate recovery destination')
        shutil.copyfile(root / 'vendor_dlkm/lib/modules' / target.name, target)
    options = recovery_options(root, data.decode('ascii').splitlines())
    if options:
        with (root / RAMDISK / 'modules.options').open('xb') as out:
            out.write(options.encode())
    (root / RAMDISK / 'modules.load.recovery').write_bytes(data)
    return copies, record


def check_indexes(directory, names, normal, plan=None):
    """The union index must not let early modprobe pull any late copy on normal boot."""
    paths = {'/lib/modules/' + name: module_name(name[:-3]) for name in names}
    rank = {n: i for i, n in enumerate(paths.values())}
    require(len(rank) == len(names), 'duplicate recovery loader identity')
    records, hard, soft = set(), set(), set()
    for line in (directory / 'modules.dep').read_text().splitlines():
        path, sep, values = line.partition(':')
        deps = values.split()
        require(sep and path in paths and path not in records and len(set(deps)) == len(deps),
                'invalid recovery dependency record')
        records.add(path)
        for dep in deps:
            require(dep in paths and rank[paths[dep]] < rank[paths[path]], 'late recovery dependency')
            hard.add((paths[dep], paths[path]))
    require(records == paths.keys(), 'recovery depmod coverage differs from load list')
    for line in (directory / 'modules.softdep').read_text().splitlines():
        words = line.partition('#')[0].split()
        if not words:
            continue
        require(len(words) >= 4 and words[0] == 'softdep', 'malformed recovery soft dependency')
        name = module_name(words[1])
        for mode, targets in softdeps([' '.join(words[2:])]).items():
            for target in targets:
                a, b = (target, name) if mode == 'pre' else (name, target)
                require(a in rank and b in rank and rank[a] < rank[b] and
                        (rank[name] >= normal or rank[target] < normal), 'invalid recovery soft dependency')
                soft.add((a, b, 'soft-' + mode))
    if plan is not None:
        expected = set()
        for edge in plan['ordering_edges']:
            a, b, kind = edge['before'], edge['after'], edge['kind']
            if a not in rank or b not in rank:
                continue
            if kind == 'hard':
                require((a, b) in hard, 'missing hard dependency in recovery index')
            elif kind.startswith('soft-'):
                expected.add((a, b, kind))
        require(soft == expected, 'recovery soft dependency index differs from plan')


def validate(root, report, plan=None):
    """Check the physical ramdisk union separately from the normal partition owners."""
    load = root / RAMDISK / 'modules.load.recovery'
    if 'recovery' not in report:
        require(not load.is_symlink() and not load.exists(), 'unexpected recovery list')
        options = root / RAMDISK / 'modules.options'
        require(not options.exists() and not options.is_symlink(), 'unexpected ramdisk options')
        return ()
    record = report['recovery']
    if plan is not None:
        _, _, expected = selection(plan, record['touch'])
        require(record == expected, 'recovery closure differs from verified plan')
    entries = [dict(e, partition=e['destination'].split('/')[0]) for e in report['modules']]
    names = recovery_modules(root, entries, validation=report)
    if 'partitions' in report:
        require(report['partitions']['vendor_boot'].get('module_options', []) ==
                recovery_options(root, names).splitlines(), 'ramdisk options metadata mismatch')
    normal = sum(e['partition'] == 'vendor_boot' for e in entries)
    require(record['added'] == [module_name(n[:-3]) for n in names[normal:]] and
            record['boot_verified'] is False and record['charging_qualified'] is False and
            not DEFERRED.intersection(module_name(n[:-3]) for n in names),
            'recovery stage metadata mismatch')
    check_indexes(root / RAMDISK, names, normal, plan)
    return names
