#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Combine the R40–44 device conversions with an optional native kernel handoff.

No proprietary data is fetched, no vendor tree is generated, and no ROM is
built. Outputs must be new and separate from the clean pinned reference.
Supply the original handoff/ directory with its sibling validation.json and
manifest.json before installing it into an Android checkout.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from annibale_ramdisk import require
from annibale_recovery_handoff import (CHARGER, CHARGER_SHA256, RAMDISK, RECOVERY_AUDIO, RECOVERY_RC,
                                       TOUCH_RC, recovery_touch)
from check_annibale_rom_paths import digest
import check_annibale_vendor_runtime as runtime
from prepare_annibale_rom_handoff import CAMERA_NODES, HANDOFF_INPUTS, REFERENCE_COMMIT, convert
from prepare_annibale_native_network import prepare as network
from prepare_annibale_os4_authsecret import convert as authsecret
from prepare_annibale_os4_media import convert as media
from prepare_annibale_os4_userspace import convert as userspace
from stage_annibale_android import loader, write_make_example

REFERENCE = REFERENCE_COMMIT
PATCHES = ('annibale-os406-services.patch', 'annibale-os406-camera-qape.patch',
           'annibale-os406-telephony.patch', 'annibale-euicc-source.patch',
           'annibale-qesdsys-source.patch', 'annibale-qesd-managers.patch',
           'annibale-native-init-owners.patch')


def verify_bundle(handoff):
    """Check the complete file inventory before consuming the handoff report."""
    require(handoff.name == 'handoff' and handoff.is_dir() and not handoff.is_symlink(),
            'expected the generated handoff/ directory')
    handoff = handoff.resolve()
    bundle = handoff.parent
    manifest = bundle/'manifest.json'
    require(manifest.is_file() and not manifest.is_symlink(), 'missing or linked handoff manifest')
    recorded = json.loads(manifest.read_bytes())
    require(isinstance(recorded, dict), 'invalid handoff manifest')
    actual = set()
    for path in bundle.rglob('*'):
        require(not path.is_symlink(), 'linked handoff input')
        if path.is_dir() or path == manifest:
            continue
        name = path.relative_to(bundle).as_posix()
        require(path.is_file() and name in recorded and
                recorded[name] == {'sha256': digest(path), 'size': path.stat().st_size},
                'unrecorded or changed handoff file: ' + name)
        actual.add(name)
    required = {'validation.json', 'annibale-rom-conversion.patch'} | {
        'handoff/' + name for name in ('Modules.mk', 'BoardConfig.mk', 'Product.mk', 'Android.bp',
                                      'Image', 'dtbo.img', 'dtbs/annibale.dtb', 'kernel-headers/Makefile',
                                      'kernel-headers/include/asm/unistd.h', 'kernel-headers/include/linux/version.h',
                                      'native-loader/system_dlkm_modprobe.sh', 'native-loader/vendor_modprobe.sh')}
    require(required <= actual == recorded.keys(), 'missing handoff files')
    report = json.loads((bundle/'validation.json').read_bytes())
    require(isinstance(report, dict) and report.get('schema_version') == 1 and
            report.get('status') == 'handoff_prepared' and report.get('flashable') is False and
            all(report.get(flag) is False for flag in ('rom_built', 'init_boot_built', 'kernel_compilation_hook')) and
            report.get('rom_reference_commit') == REFERENCE and report.get('family') in ('tfa', 'sia') and
            isinstance(report.get('release'), str) and report['release'].startswith('6.6.') and
            all(re.fullmatch('[a-f0-9]{64}', str(report.get(key)))
                for key in ('stage_validation_sha256', 'image_validation_sha256')) and
            report.get('loader_template_sha256') == digest(Path(__file__).with_name('annibale_native_loader.sh.in')) and
            report.get('header_count') == sum(name.startswith('handoff/kernel-headers/include/') and
                                               name.endswith('.h') for name in actual) > 900,
            'wrong handoff target or incomplete headers')
    return report, digest(manifest)


def verify_handoff(handoff):
    """Check normal and recovery ownership, generated loaders and Android Make order."""
    report, manifest_sha256 = verify_bundle(handoff)
    handoff = handoff.resolve()
    inventory, recovery = runtime.handoff_inventory(handoff, expected_release=report['release'])
    require(report.get('module_count') == len(inventory) and ('recovery' in report) == bool(recovery),
            'handoff module count or recovery selection differs')
    families = {'tfa': {'tfa98xx_dlkm'}, 'sia': {'sia91xx_dlkm', 'sia91xx_tuning_dlkm'}}
    require(set.union(*families.values()).intersection(inventory) == families[report['family']],
            'handoff audio family differs')
    if recovery:
        early = handoff/'modules'/RAMDISK
        expected = {'module_count': len(recovery), 'modules_load_sha256': digest(early/'modules.load.recovery'),
                    'early_init_insmods_replaced': list(RECOVERY_AUDIO), 'charger_fstab_sha256': CHARGER_SHA256,
                    'charging_qualified': False, 'recovery_image_built': False}
        if recovery_touch(recovery):
            expected['touch'] = True
        if (early/'modules.options').is_file():
            expected['ramdisk_options_sha256'] = digest(early/'modules.options')
        require(report['recovery'] == expected, 'recovery handoff metadata differs')
    # The same vendor_boot directory serves both boot modes. Regenerate the
    # actual product fragment from the normal owners, never the .ko glob.
    entries = [{'name': name, 'partition': owner['partition'],
                'destination': owner['partition'] + '/lib/modules/' + owner['filename']}
               for name, owner in inventory.items() if owner['preloaded']]
    require(len(entries) == len(inventory), 'unlisted handoff module')
    boot = [entry['name'] for entry in entries if entry['partition'] == 'vendor_boot']
    for mode, filename in [('system', 'system_dlkm_modprobe.sh'), ('vendor', 'vendor_modprobe.sh')]:
        require((handoff/'native-loader'/filename).read_bytes() == loader(mode, report['release'], boot).encode(),
                'handoff loader differs: ' + filename)
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        (out/'modules').symlink_to(handoff/'modules', target_is_directory=True)
        write_make_example(out, {'entries': entries})
        require((out/'BoardConfig.modules.mk.example').read_bytes() == (handoff/'Modules.mk').read_bytes(),
                'Modules.mk differs from the verified handoff lists')
    summary = {'manifest_sha256': manifest_sha256, 'family': report['family'], 'release': report['release'],
               'module_count': len(inventory), 'recovery_module_count': len(recovery),
               'recovery_touch': recovery_touch(recovery), 'charging_qualified': False}
    return inventory, recovery, summary


def converted_inputs(reference, handoff=None):
    files = {name: (reference/name).read_text() for name in HANDOFF_INPUTS}
    # Preserve the original standalone conversion when no kernel is supplied.
    modules, recovery, summary = CAMERA_NODES, (), None
    if handoff is not None:
        modules, recovery, summary = verify_handoff(handoff)
    if recovery:
        require(digest(reference/CHARGER) == CHARGER_SHA256, 'recovery firmware fstab changed')
        files[RECOVERY_RC] = (reference/RECOVERY_RC).read_text()
        if recovery_touch(recovery):
            require(not (reference/TOUCH_RC).exists() and not (reference/TOUCH_RC).is_symlink(),
                    'existing recovery touch script')
    converted, _ = convert(files, modules, recovery=recovery)
    return converted, summary


def prepare(reference, output, handoff=None):
    reference, output = reference.resolve(), output.resolve()
    repo = Path(__file__).resolve().parents[1]
    docs = repo/'Documentation/xiaomi'
    require(not output.exists(), 'output already exists')
    require(not output.is_relative_to(reference) and not reference.is_relative_to(output), 'overlapping paths')
    if handoff is not None:
        require(not output.is_relative_to(handoff.resolve().parent), 'output overlaps handoff bundle')
    def git(*args):
        return subprocess.check_output(['git', '-C', str(reference), *args], text=True).strip()
    require(git('rev-parse', 'HEAD') == REFERENCE, 'reference commit differs')
    require(not git('status', '--porcelain'), 'reference is dirty')
    files, summary = converted_inputs(reference, handoff)
    shutil.copytree(reference, output, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc'))
    for name, text in files.items():
        (output/name).write_text(text)
    # convert() rewrites existing owners only; the CLI patch also adds this file.
    # A continuation calling convert() directly must recreate that addition.
    shutil.copyfile(repo/'configs/annibale/native/fstab.qcom', output/'rootdir/etc/fstab.annibale-oss')
    listing = output/'proprietary-files.txt'
    listing.write_text(media(authsecret(listing.read_text()),
                             json.loads((docs/'annibale-os406-media-assets.json').read_text())))
    files = userspace({name: (output/name).read_text() for name in ('proprietary-files.txt', 'extract-files.py')},
                      json.loads((docs/'annibale-os406-userspace-assets.json').read_text()))
    for name, text in files.items():
        (output/name).write_text(text)
    for patch in PATCHES:
        subprocess.run(['git', '-C', str(output), 'apply', str(docs/'patches'/patch)], check=True)
    expected = json.loads((docs/'annibale-r40-validation.json').read_text())['prepared_list_sha256']
    require(digest(listing) == expected, 'final R40 extraction list differs')
    owner_profile = json.loads((docs/'annibale-native-init-owners.json').read_text())
    require(digest(output/'rootdir/etc/init.qcom.rc') == owner_profile['output_sha256'], 'init-owner correction differs')
    wifi_profile = json.loads((docs/'annibale-native-wifi-factory.json').read_text())
    for name, hashes in wifi_profile['files'].items():
        require(digest(output/name) == hashes['input_sha256'], 'factory Wi-Fi input changed: '+name)
    subprocess.run(['git', '-C', str(output), 'apply',
                    str(docs/'patches/annibale-native-wifi-factory.patch')], check=True)
    for name, hashes in wifi_profile['files'].items():
        require(digest(output/name) == hashes['output_sha256'], 'factory Wi-Fi output differs: '+name)
    network(output)
    require((output/'rootdir/etc/fstab.qcom').read_bytes() == (reference/'rootdir/etc/fstab.qcom').read_bytes(),
            'recovery fstab changed')
    report = {'status': 'device_source_restored', 'reference_commit': REFERENCE,
              'files_sha256': {str(p.relative_to(output)): digest(p) for p in sorted(output.rglob('*')) if p.is_file()},
              'new_fstab_included': True, 'recovery_fstab_unchanged': True,
              'proprietary_inputs_verified': False, 'vendor_generated': False, 'rom_built': False,
              'instructions': 'Install one R41 handoff separately; regenerate vendor with stock and R38-R40 supplements.'}
    if summary is not None:
        report['handoff'] = summary
        report['instructions'] = ('Install the verified handoff separately. Do not reapply its device patch. '
                                  'Regenerate vendor with stock and R38-R40 supplements.')
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--reference', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--report', type=Path, required=True)
    ap.add_argument('--handoff', type=Path, help='Original generated handoff/ with sibling manifest and validation')
    args = ap.parse_args()
    for tree in (args.reference, args.output):
        require(not args.report.resolve().is_relative_to(tree.resolve()), 'report overlaps device source tree')
    if args.handoff is not None:
        require(not args.report.resolve().is_relative_to(args.handoff.resolve().parent),
                'report overlaps handoff bundle')
    report = prepare(args.reference, args.output, args.handoff)
    args.report.write_text(json.dumps(report, indent=2) + '\n')
    print('PASS: restored complete converted source tree including native fstab; ROM unbuilt')


if __name__ == '__main__':
    main()
