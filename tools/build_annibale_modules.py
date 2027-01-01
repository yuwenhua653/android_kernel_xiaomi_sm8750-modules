#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build Annibale external module profiles with one strict modpost.

Copies source into a fresh staging tree. No installation or flashing. This is
link qualification of the LOS media baseline plus Annibale touch/PHY changes,
not a claim of complete Xiaomi display, audio or camera support.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from annibale_services import FAN_GROUP, SERVICE_GROUPS, verify_fan, verify_services
from audit_annibale_stock import exports
from verify_annibale_modules import module_info, sections, verify
import qualify_annibale_mitee as mitee


GROUPS = (
    'qcom/opensource/mm-drivers/msm_ext_display',
    'qcom/opensource/mm-drivers/hw_fence',
    'qcom/opensource/mm-drivers/sync_fence',
    'qcom/opensource/mmrm-driver',
    'qcom/opensource/synx-kernel',
    'qcom/opensource/securemsm-kernel',
    'qcom/opensource/display-drivers',
    'qcom/opensource/audio-kernel',
    'qcom/opensource/camera-kernel',
    'qcom/opensource/dsp-kernel',
    'nxp/opensource/driver',
    'xiaomi/touch/annibale',
)

# These share real providers with the media group (SYNX, MMRM, audio and DSP).
# Keep them in the same modpost; never import symvers from another kernel.
PLATFORM_GROUPS = (
    'qcom/opensource/graphics-kernel',
    'qcom/opensource/video-driver',
    'qcom/opensource/eva-kernel',
    'qcom/opensource/data-kernel/drivers/smem-mailbox',
    'qcom/opensource/wlan/platform',
    'qcom/opensource/bt-kernel',
    'qcom/opensource/spu-kernel',
)

NETWORK_GROUPS = (
    'qcom/opensource/dataipa/drivers/platform/msm',
    'qcom/opensource/datarmnet/core',
    *(f'qcom/opensource/datarmnet-ext/{group}' for group in
      ('mem', 'aps', 'offload', 'perf', 'perf_tether', 'sch', 'shs', 'wlan')),
    'qcom/opensource/wlan/qcacld-3.0',
)
NETWORK_SOURCES = (
    'qcom/opensource/dataipa/config',
    'qcom/opensource/wlan/qca-wifi-host-cmn',
    'qcom/opensource/wlan/fw-api',
)


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def validate_stage(stage, sources, symlinks):
    """A shared-source directory link is part of the build input, not a copy."""
    for name, target in symlinks.items():
        path = stage / name
        if not path.is_symlink() or os.readlink(path) != target:
            raise ValueError(f'staged symlink differs: {name}; use a fresh stage')
        if not path.resolve(strict=True).is_relative_to(stage.resolve()):
            raise ValueError(f'staged symlink escapes build: {name}')
    for name, digest in sources.items():
        path = stage / name
        if (not path.is_file() or not path.resolve().is_relative_to(stage.resolve())
                or sha256(path) != digest):
            raise ValueError(f'staged source differs: {name}; use a fresh stage')


def build_options(kernel, stage, profile='media'):
    qcom = stage / 'qcom/opensource'
    mm = qcom / 'mm-drivers'
    options = [
        f'KERNEL_SRC={kernel}', f'KERNEL_ROOT={kernel}',
        f'DISPLAY_ROOT={qcom / "display-drivers"}',
        f'AUDIO_ROOT={qcom / "audio-kernel"}',
        f'CAMERA_KERNEL_ROOT={qcom / "camera-kernel"}',
        f'SSG_MODULE_ROOT={qcom / "securemsm-kernel"}',
        f'MMRM_ROOT={qcom / "mmrm-driver"}',
        f'SYNX_ROOT={qcom / "synx-kernel"}',
        f'DSP_ROOT={qcom / "dsp-kernel"}',
        f'KGSL_PATH={qcom / "graphics-kernel"}',
        f'VIDEO_ROOT={qcom / "video-driver"}',
        'VIDEO_DRIVER_VARIANT=msm_video',
        f'EVA_ROOT={qcom / "eva-kernel"}',
        f'SMEM_MAILBOX_ROOT={qcom / "data-kernel/drivers/smem-mailbox"}',
        f'WLAN_PLATFORM_ROOT={qcom / "wlan/platform"}',
        f'BT_ROOT={qcom / "bt-kernel"}',
        f'SPU_ROOT={qcom / "spu-kernel"}',
        f'NFC_ROOT={stage / "nxp/opensource/driver"}',
        f'MSM_EXT_DISPLAY_ROOT={mm}',
        f'MSM_HW_FENCE_ROOT={mm}/', f'SYNC_FENCE_ROOT={mm}/',
        'MODNAME=annibale', 'CONFIG_DRM_MSM=m',
        'CONFIG_TOUCHSCREEN_XIAOMI_ANNIBALE=m',
        'CONFIG_DISABLE_TEST_MODULES=y',
    ]
    if profile in ('network', 'audio'):
        options += [
            f'RMNET_CORE_INC_DIR={qcom / "datarmnet/core"}',
            f'WLAN_ROOT={qcom / "wlan/qcacld-3.0"}',
            f'WLAN_COMMON_INC={qcom / "wlan/qca-wifi-host-cmn"}',
            f'WLAN_FW_API={qcom / "wlan/fw-api"}',
            'WLAN_COMMON_ROOT=cmn',
            'WLAN_MODNAME=qca_cld3_kiwi_v2',
            'CONFIG_QCA_CLD_WLAN=m', 'CONFIG_QCA_WIFI_ISOC=0',
            'CONFIG_QCA_WIFI_2_0=1', 'CONFIG_IPA_OUT_OF_TREE=y',
            'CONFIG_QCA_CLD_WLAN_PROFILE=sun_gki_kiwi-v2',
            'WLAN_PROFILE=kiwi_v2', 'DYNAMIC_SINGLE_CHIP=kiwi_v2',
            'DEVNAME=kiwi_v2', 'CONFIG_IPA_KERNEL_TESTS_MODULE=n',
        ]
    if profile == 'audio':
        options += ['CONFIG_XIAOMI_ANNIBALE_AUDIO=y',
                    'CONFIG_XIAOMI_ANNIBALE_AUDIO_MODULES=m',
                    'CONFIG_XIAOMI_ANNIBALE_NFC_SECURE=y',
                    'CONFIG_XIAOMI_ANNIBALE_CAMERA_MODULES=m',
                    'CONFIG_XIAOMI_ANNIBALE_IPCLITE_TEST=m']
    return options


def verify_synx_ipclite_test(stage, modules):
    module = modules.get('ipclite_test', {})
    expected = stage / 'qcom/opensource/synx-kernel/msm/synx/test/ipclite_test.ko'
    if module.get('path') != str(expected) or 'ipclite' not in module.get('depends', []):
        raise ValueError('missing verified SYNX ipclite_test.ko linked against ipclite')


def verify_board_interfaces(stage, modules, walt_camera):
    camera = 'camera-kernel/drivers/'
    audio = 'audio-kernel/asoc/codecs/'
    expected = {'cameralog': camera + 'cam_log/cameralog.ko',
                'typec_analog_acc_dlkm': audio + 'typec_analog_acc_dlkm.ko',
                'lpass_cdc_dlkm': audio + 'lpass-cdc/lpass_cdc_dlkm.ko'}
    # Versioned imports and real __kcrctab exports from the OS4.0.6 normal modules.
    interfaces = [
        ('cameralog', 'camlog_send_message', 0x0b8a021c, None),
        ('typec_analog_acc_dlkm', 'typec_analog_acc_init', 0x7c1d7f8e, 'lpass_cdc_dlkm'),
        ('ucsi_qti_glink', 'register_ucsi_glink_notifier', 0x0d7eb52b, 'typec_analog_acc_dlkm'),
    ]
    # The rebuilt driver also drains UCSI at teardown. UCSI's unregister CRC is
    # present in the stock provider. The LPASS exit interface is new to the pair.
    interfaces += [
        ('ucsi_qti_glink', 'unregister_ucsi_glink_notifier', 0x44627504, 'typec_analog_acc_dlkm'),
        ('typec_analog_acc_dlkm', 'typec_analog_acc_exit', 0x45ae14a5, 'lpass_cdc_dlkm'),
    ]
    if walt_camera:
        expected['mi_cam'] = camera + 'mi_cam/mi_cam.ko'
        interfaces += [
            ('mi_cam', 'micam_amu_data', 0x4e9fca51, None),
            ('sched_walt', 'register_micam_cpu_cycles_calibration_hook', 0x7933f52a, 'mi_cam'),
            ('sched_walt', 'unregister_micam_cpu_cycles_calibration_hook', 0xc3bd8897, 'mi_cam'),
        ]
    for name, relative in expected.items():
        if modules.get(name, {}).get('path') != str(stage / 'qcom/opensource' / relative):
            raise ValueError(f'{name}: missing verified source build at {relative}')
    export_maps, import_maps = {}, {}
    for provider, symbol, crc, consumer in interfaces:
        if provider not in modules:
            raise ValueError(f'{symbol}: missing module provider {provider}')
        if provider not in export_maps:
            export_maps[provider] = exports(Path(modules[provider]['path']))
        values = [(provider, 'export', export_maps[provider].get(symbol))]
        if consumer:
            if provider not in modules[consumer]['depends']:
                raise ValueError(f'{consumer}: missing ELF dependency on {provider}')
            if consumer not in import_maps:
                _, import_maps[consumer] = module_info(Path(modules[consumer]['path']))
            values.append((consumer, 'import', import_maps[consumer].get(symbol)))
        for name, kind, actual in values:
            if actual != crc:
                found = f'{actual:#010x}' if actual is not None else 'missing'
                raise ValueError(f'{name}: {kind} {symbol} CRC {found}, expected {crc:#010x}')


def verify_camera_messenger(stage, modules):
    path = stage / 'qcom/opensource/camera-kernel/drivers/cam_msger/cameramsger.ko'
    if modules.get('cameramsger', {}).get('path') != str(path):
        raise ValueError('missing verified Annibale cameramsger.ko')
    # These hooks drive both scheduler placement and Binder/F2FS file-open tracking.
    expected = {'android_rvh_is_cpu_allowed': 0x31048a99,
                'android_rvh_can_migrate_task': 0x47b7bc68,
                'android_rvh_select_task_rq_fair': 0x5fa4e6b5,
                'android_rvh_sched_newidle_balance': 0xb13f8066,
                'android_vh_binder_proc_transaction': 0x0b01d419,
                'android_vh_binder_transaction_received': 0x36ae4490,
                'android_vh_f2fs_file_open': 0x1a3fc75f}
    _, imports = module_info(path)
    for hook, crc in expected.items():
        if imports.get('__tracepoint_' + hook) != crc:
            raise ValueError(f'cameramsger: missing or mismatched {hook}, expected {crc:#010x}')
    strings = b'\0'.join(data for name, data in sections(path).items() if name.startswith('.rodata'))
    for node in (b'cam_msger\0', b'cam_intentaware_fsys\0'):
        if node not in strings:
            raise ValueError(f'cameramsger: missing interface name {node!r}')


def verify_thermal_hal(kout, modules):
    path = kout / 'drivers/thermal/mi_thermal_interface.ko'
    if modules.get('mi_thermal_interface', {}).get('path') != str(path):
        raise ValueError('missing source-built Annibale thermal HAL interface')
    names = set("""temp_state cpu_limits sconfig screen_state boost board_sensor board_sensor_temp
        board_sensor_second_temp board_sensor_other_temp balance_mode modem_limit wifi_limit flash_state
        torch_level torch_real_level thermal_max_brightness display_therm_temp voice_limit super_hdr
        cloud_game dynamic_tj market_download_limit board_sensor_temp_comp poor_modem_limit
        cpu_nolimit_temp ntn_limit modem_level ambient_sensor ambient_sensor_temp boot_complete
        charger_temp usb_online powersave_mode power_level""".split())
    symbols = sections(path).get('.strtab', b'').split(b'\0')
    attributes = {token.split(b'.', 1)[0][9:].decode('ascii') for token in symbols
                  if token.startswith(b'dev_attr_')}
    if names - attributes:
        raise ValueError(f'thermal: missing sysfs attributes {sorted(names - attributes)}')


def verify_annibale_codecs(stage, modules):
    root = stage / 'qcom/opensource/audio-kernel/asoc/codecs'
    sdca = 'sdca_registers_dlkm'
    targets = {sdca: (root / (sdca + '.ko'), ()),
               'wcd9378_dlkm': (root / 'wcd9378/wcd9378_dlkm.ko', (sdca,))}
    for family, deps in [('aw882xx', ('miev', 'machine_dlkm')), ('fs19xx', ('miev', 'machine_dlkm')),
                         ('cs35l43', ('miev', 'cs_dsp')), ('tas25xx', ())]:
        name = family + '_dlkm'
        targets[name] = (root / family / (name + '.ko'), deps)
    for name, (path, required) in targets.items():
        module = modules.get(name, {})
        if module.get('path') != str(path) or set(required) - set(module.get('depends', ())):
            raise ValueError(f'{name}: expected source path {path} and providers {required}')
    provided = exports(targets[sdca][0])
    _, used = module_info(targets['wcd9378_dlkm'][0])
    for symbol, crc in [('sdca_devices_debugfs_dentry_create', 0xa36f0feb),
                        ('sdca_devices_debugfs_dentry_remove', 0x6d7d7cff)]:
        if provided.get(symbol) != crc or used.get(symbol) != crc:
            raise ValueError(f'wcd9378: SDCA provider or consumer disagrees with stock {symbol}')
    codec = targets['wcd9378_dlkm'][0]
    machine = root.parent / 'machine_dlkm.ko'
    symbol = 'wcd9378_mbhc_hs_detect'
    _, machine_imports = module_info(machine)
    if exports(codec).get(symbol) != 0x7fcc9736 or machine_imports.get(symbol) != 0x7fcc9736:
        raise ValueError('machine/WCD9378 headset detection interface differs from both ROMs')
    if not any(b'USB Headset Direction\0' in data for section, data in sections(machine).items()
               if section.startswith('.rodata')):
        raise ValueError('machine_dlkm: missing USB Headset Direction mixer control')


def verify_secure_nfc(stage, modules):
    path = stage / 'nxp/opensource/driver/nxp-nci.ko'
    nfc = modules.get('nxp_nci', {})
    if nfc.get('path') != str(path) or 'smcinvoke_dlkm' not in nfc.get('depends', ()):
        raise ValueError('nxp_nci: expected source build with smcinvoke_dlkm dependency')
    _, imports = module_info(path)
    if imports.get('get_client_env_object') != 0x2b040504:
        raise ValueError('nxp_nci: missing stock get_client_env_object interface')


def verify_bootinfo(kout, modules):
    path = kout / 'drivers/misc/bootinfo.ko'
    module = modules.get('bootinfo', {})
    if module.get('path') != str(path) or module['depends']:
        raise ValueError('missing independent Annibale bootinfo.ko')
    info, _ = module_info(path)
    if sorted(info.get('parmtype', [])) != ['pdreason:string', 'pureason:string']:
        raise ValueError('bootinfo: expected PMIC pureason and pdreason string parameters')
    strings = b'\0'.join(data for name, data in sections(path).items() if name.startswith('.rodata'))
    for name in ('bootinfo', 'powerup_reason', 'poweroff_reason', 'powerup_reason_details',
                 'poweroff_reason_details'):
        if name.encode() + b'\0' not in strings:
            raise ValueError(f'bootinfo: missing sysfs interface {name}')


def verify_sched_penalty(kout, modules):
    from plan_annibale_modules import softdeps

    module = modules.get('sched_penalty', {})
    path = kout / 'kernel/sched/walt/sched-penalty.ko'
    if module.get('path') != str(path):
        raise ValueError('missing verified Annibale sched-penalty.ko')
    order = softdeps(module['softdep'])
    if module['depends'] or order['pre'] or set(order['post']) != {'sched_walt', 'msm_performance'}:
        raise ValueError('sched_penalty: expected post dependencies on sched_walt and msm_performance')
    _, imports = module_info(path)
    missing = {'__tracepoint_android_rvh_before_do_sched_yield', '__tracepoint_android_vh_exit_check',
               'usleep_range_state', 'sched_clock'} - imports.keys()
    if missing:
        raise ValueError(f'sched_penalty: missing kernel interfaces {sorted(missing)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--kernel-out', type=Path, required=True)
    parser.add_argument('--clang-bin', type=Path, required=True)
    parser.add_argument('--kernel-tools-bin', type=Path,
                        help='AOSP kernel-build-tools/linux-x86/bin (pahole and adjacent libelf)')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--jobs', type=int, choices=range(1, 10), default=3)
    parser.add_argument('--profile', choices=('media', 'platform', 'network', 'audio'), default='media',
                        help='platform adds GPU/video/CNSS/BT/SPU; network also adds Kiwi-v2 WLAN and IPA/RMNET; audio adds opt-in Annibale smartpa')
    parser.add_argument('--experimental-sla', action='store_true',
                        help='explicit qualification only: build SLA; no default enable or hardware qualification')
    parser.add_argument('--mitee-source', type=Path,
                        help='pinned ported/mitee_dlkm directory for joint audio-profile modpost')
    parser.add_argument('--objects', action='store_true',
                        help='compile directories only; no modpost or loadable modules')
    parser.add_argument('--resume-stage', type=Path,
                        help='reuse a stage only if all source hashes still match')
    args = parser.parse_args()
    if args.mitee_source and (args.profile != 'audio' or args.objects):
        parser.error('--mitee-source requires the complete audio profile')
    repo = Path(__file__).resolve().parents[1]
    kernel, kout, clang, output = (p.resolve() for p in
                                  (args.kernel, args.kernel_out, args.clang_bin, args.output))
    for tree in (repo, kernel, kout):
        if output == tree or tree in output.parents:
            parser.error('--output must be outside source and kernel-output trees')
    required = [kernel / 'Makefile', kout / '.config',
                kout / 'include/generated/autoconf.h',
                kout / 'include/config/kernel.release', clang / 'clang']
    if not args.objects:
        required += [kout / 'Module.symvers', kout / 'vmlinux',
                     kout / 'arch/arm64/boot/Image', kout / 'modules.order',
                     kout / 'modules.builtin']
    for path in required:
        if not path.is_file() or path.stat().st_size == 0:
            parser.error(f'missing/non-complete kernel input: {path}')
    config = (kout / '.config').read_text()
    for option in ['CONFIG_ARCH_SUN=y', 'CONFIG_MODULES=y',
                   'CONFIG_QCOM_PANEL_EVENT_NOTIFIER=m']:
        if option not in config.splitlines():
            parser.error(f'required kernel option missing: {option}')
    if args.profile != 'media':
        for option in ('CONFIG_QCOM_SPSS=m', 'CONFIG_RPMSG_QCOM_GLINK_SPSS=m'):
            if option not in config.splitlines():
                parser.error(f'required SPU provider configuration missing: {option}')
    if not args.objects and not (kout / 'Module.symvers').read_text().strip():
        parser.error('kernel Module.symvers must not be empty')
    env = dict(os.environ, PATH=f'{clang}:{os.environ.get("PATH", "")}')
    host_options = []
    if args.kernel_tools_bin:
        kernel_tools = args.kernel_tools_bin.resolve()
        root = kernel_tools.parent
        for path in (kernel_tools / 'pahole', root / 'include/libelf.h', root / 'lib64/libelf.so'):
            if not path.is_file():
                parser.error(f'missing kernel build tool input: {path}')
        env['PATH'] = f'{kernel_tools}:{env["PATH"]}'
        host_options = [f'HOSTCFLAGS={env.get("HOSTCFLAGS", "")} -I{root}/include',
                        f'HOSTLDFLAGS={env.get("HOSTLDFLAGS", "")} -L{root}/lib64 -Wl,-rpath,{root}/lib64']
    if 'CONFIG_DEBUG_INFO_BTF_MODULES=y' in config.splitlines() and not shutil.which('pahole', path=env['PATH']):
        parser.error('BTF modules require pahole; supply --kernel-tools-bin or install host pahole')
    for key in ('KBUILD_MODPOST_WARN', 'KBUILD_MODPOST_NOFINAL', 'KBUILD_EXTRA_SYMBOLS',
                'KBUILD_MIXED_TREE', 'KBUILD_MODPOST_ALLOW_MISSING_NAMESPACE_IMPORTS'):
        if env.get(key):
            parser.error(f'unset {key}: qualification must use strict complete inputs')
    output.mkdir(parents=True, exist_ok=True)
    groups = GROUPS + (PLATFORM_GROUPS if args.profile != 'media' else ())
    if args.profile in ('network', 'audio'):
        groups += NETWORK_GROUPS
    if args.profile == 'audio':
        groups += tuple(SERVICE_GROUPS)
        if 'CONFIG_XM_POWER_SUPPLY=m' in config.splitlines():
            groups += (FAN_GROUP,)
    if args.experimental_sla:
        groups += ('xiaomi/sla/annibale',)
    copy_groups = (*groups, 'qcom/opensource/mm-drivers/config')
    if args.profile in ('network', 'audio'):
        copy_groups += NETWORK_SOURCES
    generated = {}
    if args.mitee_source:
        generated = mitee.joint_sources(args.mitee_source)
        groups += (mitee.GROUP,)
    kbuild = '# SPDX-License-Identifier: GPL-2.0-only\n' + ''.join(f'obj-m += {g}/\n' for g in groups)
    sources = {str(p.relative_to(repo)): sha256(p) for group in copy_groups
               for p in sorted((repo / group).rglob('*')) if p.is_file()}
    symlinks = {str(p.relative_to(repo)): os.readlink(p) for group in copy_groups
                for p in sorted((repo / group).rglob('*')) if p.is_symlink()}
    for name, target in symlinks.items():
        if Path(target).is_absolute() or not (repo / name).resolve(strict=True).is_relative_to(repo):
            parser.error(f'source symlink is not internal and relative: {name}')
    generated['Kbuild'] = kbuild.encode()
    sources.update({name: hashlib.sha256(data).hexdigest() for name, data in generated.items()})
    if args.resume_stage:
        stage = args.resume_stage.resolve()
        if stage.parent != output:
            parser.error('--resume-stage must be a direct child of --output')
        previous = json.loads((stage / 'build.json').read_text())
        if previous['source_files'] != sources:
            parser.error('source changes require a fresh stage; existing artifacts preserved')
        if previous.get('source_symlinks', {}) != symlinks:
            parser.error('symlink changes require a fresh stage; existing artifacts preserved')
    else:
        stage = Path(tempfile.mkdtemp(prefix='modules-', dir=output))
        for group in copy_groups:
            shutil.copytree(repo / group, stage / group, symlinks=True)
        for name, data in generated.items():
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(data)
    try:
        validate_stage(stage, sources, symlinks)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    command = ['make', '-C', str(kernel), f'O={kout}', f'M={stage}',
               'ARCH=arm64', 'LLVM=1', 'LLVM_IAS=1', 'HOSTCC=gcc', f'-j{args.jobs}']
    command += host_options
    command += build_options(kernel, stage, args.profile)
    if args.experimental_sla:
        command += ['CONFIG_XIAOMI_ANNIBALE_SLA=m']
    command += ([f'{g}/' for g in groups] if args.objects else ['modules'])
    inputs = {str(p): sha256(p) for p in required if p != clang / 'clang'}
    metadata = {'stage': str(stage), 'profile': args.profile, 'experimental_sla': args.experimental_sla,
                'command': command, 'kernel_inputs': inputs,
                'objects_only': args.objects,
                'source_commit': subprocess.check_output(
                    ['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip(),
                'source_dirty': bool(subprocess.check_output(
                    ['git', '-C', str(repo), 'status', '--porcelain'], text=True).strip()),
                'source_files': sources, 'source_symlinks': symlinks}
    (stage / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print('Staged sources:', stage, flush=True)
    print('Validation:', 'objects only' if args.objects else 'modules with strict modpost', flush=True)
    with (stage / 'build.log').open('w') as log:
        result = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT)
    metadata['returncode'] = result.returncode
    metadata['make_returncode'] = result.returncode
    metadata['verification_status'] = 'not_run'
    metadata['kernel_inputs_unchanged'] = all(sha256(Path(p)) == digest
                                             for p, digest in inputs.items())
    metadata['modules'] = [{ 'path': str(p.relative_to(stage)), 'sha256': sha256(p)}
                           for p in sorted(stage.rglob('*.ko'))]
    (stage / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print('Build log:', stage / 'build.log', flush=True)
    if result.returncode:
        failed_log = (stage / 'build.log').read_text()
        lines = failed_log.splitlines()
        failures = [i for i, line in enumerate(lines) if re.search(
            r'error:|fatal error|Argument list too long|No such file|not found|Killed|\*\*\*',
            line, re.IGNORECASE)]
        if failures:
            print('First build failure context:', flush=True)
            first = failures[0]
            print('\n'.join(lines[max(0, first - 5):first + 16]), flush=True)
        print('Build log tail:', flush=True)
        print(failed_log[-10000:], flush=True)
    if not metadata['kernel_inputs_unchanged']:
        print('FAIL: kernel inputs changed during the build', flush=True)
        metadata['returncode'] = 1
        (stage / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
        return 1
    if not result.returncode and not args.objects:
        try:
            report = verify(kout, stage)
            if args.mitee_source:
                metadata['mitee_abi'] = mitee.verify_joint(stage, report)
            elif 'mitee_dlkm' in report['modules']:
                raise ValueError('unexpected MiTEE module without pinned source')
            required_names = {'camera', 'msm_drm', 'machine_dlkm', 'nxp_nci',
                              'frpc_adsprpc', 'goodix_core', 'xiaomi_touch',
                              'msm_ext_display', 'msm_hw_fence', 'synx_driver'}
            if args.profile != 'media':
                required_names |= {'msm_kgsl', 'msm_video', 'msm_eva', 'smem_mailbox',
                                   'cnss2', 'icnss2', 'cnss_utils', 'cnss_prealloc',
                                   'cnss_nl', 'cnss_plat_ipc_qmi_svc',
                                   'wlan_firmware_service', 'btpower',
                                   'btfmcodec', 'bt_fm_swr', 'btfm_slim_codec',
                                   'radio_i2c_rtc6226_qca', 'spcom', 'spss_utils'}
            if args.profile in ('network', 'audio'):
                required_names |= {'qca_cld3_kiwi_v2', 'gsim', 'ipam', 'ipanetm',
                                   'rmnet_core', 'rmnet_ctl', 'rmnet_mem', 'rmnet_aps',
                                   'rmnet_offload', 'rmnet_perf', 'rmnet_perf_tether',
                                   'rmnet_sch', 'rmnet_shs', 'rmnet_wlan'}
            if args.profile == 'audio':
                required_names |= {'tfa98xx_dlkm', 'sia91xx_dlkm', 'sia91xx_tuning_dlkm'}
                verify_synx_ipclite_test(stage, report['modules'])
                verify_board_interfaces(stage, report['modules'], 'CONFIG_MI_CAM_WALT=y' in config.splitlines())
                verify_camera_messenger(stage, report['modules'])
                verify_secure_nfc(stage, report['modules'])
                verify_annibale_codecs(stage, report['modules'])
                verify_services(stage, report['modules'])
                if FAN_GROUP in groups:
                    verify_fan(stage, report['modules'])
                if 'CONFIG_MI_THERMAL_INTERFACE=m' in config.splitlines():
                    verify_thermal_hal(kout, report['modules'])
                if 'CONFIG_XIAOMI_PMIC_BOOTINFO=m' in config.splitlines():
                    verify_bootinfo(kout, report['modules'])
                if 'CONFIG_MI_SCHED_PENALTY=m' in config.splitlines():
                    verify_sched_penalty(kout, report['modules'])
            if args.experimental_sla:
                required_names.add('sla')
            missing = required_names - report['modules'].keys()
            if missing:
                raise ValueError(f'missing selected modules: {sorted(missing)}')
        except (ValueError, OSError) as error:
            print(f'FAIL: post-link verification: {error}', flush=True)
            metadata.update(returncode=1, verification_status='failed', verification_error=str(error))
            (stage / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
            return 1
        (stage / 'verification.json').write_text(json.dumps(report, indent=2) + '\n')
        metadata['verification_status'] = 'passed'
        (stage / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
        print(f'PASS: {report["external_module_count"]} external modules, '
              'same-build CRCs, ARM64, vermagic and dependency presence', flush=True)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())

