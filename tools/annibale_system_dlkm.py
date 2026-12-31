# SPDX-License-Identifier: GPL-2.0-only
"""Select source-built OS4 connectivity drivers and verify the system load list."""
import hashlib
from pathlib import Path

from annibale_module_parameters import module_parameters
from audit_annibale_stock import exports
from verify_annibale_modules import module_info


LOAD_SHA256 = 'aa93a85185742ca644cd7f03dad6b04210afffa455f83ca901b166a15dc41a5e'
# SHA256 of concatenated binary SHA256 digests in the original 78-entry order.
ELF_SET_SHA256 = '75595ab22f93f71ad1d34bc42bddf48f92c1f4f18168a639fd16ca57952d1d37'
STOCK_RELEASE = 'OS4.0.6.0.XPKCNXM'
PROFILE = 'os4-connectivity-v1'
EARLY = {'zram', 'zsmalloc'}
COMMON = {'rfkill', 'libarc4'}
# Restrict each provider to the reviewed in-tree source and hard dependencies.
NETWORK = {
    'bluetooth': ('net/bluetooth/bluetooth', 'rfkill'),
    'btbcm': ('drivers/bluetooth/btbcm', 'bluetooth'),
    'btqca': ('drivers/bluetooth/btqca', 'bluetooth'),
    'btsdio': ('drivers/bluetooth/btsdio', 'bluetooth'),
    'hci_uart': ('drivers/bluetooth/hci_uart', 'bluetooth btbcm btqca'),
    'rfcomm': ('net/bluetooth/rfcomm/rfcomm', 'bluetooth'),
    'hidp': ('net/bluetooth/hidp/hidp', 'bluetooth'),
    'nfc': ('net/nfc/nfc', 'rfkill'),
    '8021q': ('net/8021q/8021q', ''),
    'mii': ('drivers/net/mii', ''),
    'usbnet': ('drivers/net/usb/usbnet', 'mii'),
    'asix': ('drivers/net/usb/asix', 'mii usbnet'),
    'ax88179_178a': ('drivers/net/usb/ax88179_178a', 'mii usbnet'),
    'cdc_ether': ('drivers/net/usb/cdc_ether', 'usbnet'),
    'cdc_eem': ('drivers/net/usb/cdc_eem', 'usbnet'),
    'cdc_ncm': ('drivers/net/usb/cdc_ncm', 'cdc_ether usbnet'),
    'aqc111': ('drivers/net/usb/aqc111', 'usbnet'),
    'rtl8150': ('drivers/net/usb/rtl8150', ''),
    'r8152': ('drivers/net/usb/r8152', 'mii'),
    'r8153_ecm': ('drivers/net/usb/r8153_ecm', 'cdc_ether r8152 usbnet'),
    'usbserial': ('drivers/usb/serial/usbserial', ''),
    'cdc_acm': ('drivers/usb/class/cdc-acm', ''),
}
FIRMWARE = {'rtl_nic/rtl' + name + '.fw' for name in (
    '8153a-2', '8153a-3', '8153a-4', '8153b-2', '8153c-1', '8156a-2', '8156b-2')}
EXTRA_ALIASES = {
    'r8152': {'usb:v20F4pE02Bd*dc*dsc*dp*ic*isc*ip*in*'},
    'cdc_acm': {'usb:v04B8p0D12d*dc*dsc*dp*ic*isc*ip*in*',
                'usb:v17EFp6161d*dc*dsc*dp*ic02isc*ip*in*',
                'usb:v1A86p55D3d*dc*dsc*dp*ic*isc*ip*in*'},
}


def require(ok, message):
    if not ok:
        raise ValueError('OS4 system_dlkm: ' + message)


def add_connectivity(policy):
    require(policy.get('os4_services') is True and policy['reference']['hyperos'] == STOCK_RELEASE,
            'requires the reviewed OS4 service plan')
    require('system_connectivity' not in policy and
            not set(policy['roots']).intersection(NETWORK) and
            not any(r['name'].replace('-', '_') in NETWORK for r in policy['ownership']),
            'existing selection')
    policy['system_connectivity'] = PROFILE
    policy['reference']['oss_placement']['system_load_sha256'] = LOAD_SHA256
    policy['roots'].extend(NETWORK)
    policy['ownership'].extend({
        'name': name, 'source': 'source-build', 'partition': 'system_dlkm',
        'reason': 'OS4 system connectivity subset. Requires the paired OSS build.'
    } for name in NETWORK)


def check_connectivity(policy, modules, owners, builtins):
    marked = 'system_connectivity' in policy
    digest = policy['reference']['oss_placement'].get('system_load_sha256')
    if not marked:
        require(digest is None and not set(owners).intersection(NETWORK), 'unselected provider')
        return
    require(policy['system_connectivity'] == PROFILE and policy.get('os4_services') is True
            and policy['reference'].get('hyperos') == STOCK_RELEASE and digest == LOAD_SHA256,
            'unreviewed system profile')
    expected = COMMON | NETWORK.keys()
    require({n for n, p in owners.items() if p == 'system_dlkm'} == expected
            and all(owners.get(n) == 'vendor_boot' for n in EARLY)
            and not (expected | EARLY).intersection(builtins), 'wrong partition or duplicate builtin')
    # O= is chosen by the builder. Anchor the reviewed paths to the same
    # verified in-tree providers rather than a literal directory name.
    rfkill = Path(modules.get('rfkill', {}).get('path', ''))
    require(rfkill.is_absolute() and '..' not in rfkill.parts and
            rfkill.parts[-3:] == ('net', 'rfkill', 'rfkill.ko'), 'missing in-tree rfkill anchor')
    kernel = rfkill.parents[2]
    for provider, relative in (('libarc4', 'lib/crypto/libarc4.ko'),
                               ('zram', 'drivers/block/zram/zram.ko'),
                               ('zsmalloc', 'mm/zsmalloc.ko')):
        require(Path(modules.get(provider, {}).get('path', '')) == kernel / relative,
                'mixed system provider roots: ' + provider)
    for name, (source, deps) in NETWORK.items():
        record = modules.get(name, {})
        require(policy['roots'].count(name) == 1 and
                Path(record.get('path', '')) == kernel / (source + '.ko'),
                'wrong source or selection: ' + name)
        require(sorted(record.get('depends', ())) == deps.split() and record.get('softdep') == []
                and set(record.get('firmware', ())) == (FIRMWARE if name == 'r8152' else set()),
                'wrong dependency or firmware: ' + name)


def compare_stock(directory, verified, installed):
    """Use only the pinned list and reference ELFs for comparison. Never install them."""
    listing = directory / 'modules.load'
    require(not listing.is_symlink(), 'unexpected list symlink')
    raw = listing.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == LOAD_SHA256, 'unexpected stock list')
    files = raw.decode('ascii').splitlines()
    names = {Path(f).stem.replace('-', '_') for f in files}
    require(len(files) == len(names) == 78 and EARLY | COMMON | NETWORK.keys() <= names,
            'incomplete or duplicate list')
    require({n for n, p in installed.items() if p == 'system_dlkm'} == COMMON | NETWORK.keys()
            and all(installed.get(n) == 'vendor_boot' for n in EARLY),
            'unexpected installed selection')
    manifest = hashlib.sha256()
    for filename in files:
        path = directory / filename
        require(path.is_file() and not path.is_symlink(), 'wrong reference: ' + filename)
        with path.open('rb') as file:
            manifest.update(hashlib.file_digest(file, 'sha256').digest())
    require(manifest.hexdigest() == ELF_SET_SHA256, 'wrong reference ELF set')
    totals = dict(common_imports=0, reference_exports=0, parameters=0)
    details = {}
    for filename in files:
        name = Path(filename).stem.replace('-', '_')
        src = Path(verified['modules'][name]['path'])
        orig = directory / filename
        require(src.name == filename and not orig.is_symlink() and orig.is_file(), name)
        old, previous = module_info(orig)
        new, current = module_info(src)
        require(old.get('name') == new.get('name') == [name] and
                new.get('vermagic') == [verified['vermagic']], 'ELF identity: ' + name)
        for key in ('depends', 'softdep', 'firmware', 'parmtype'):
            require(sorted(old.get(key, [])) == sorted(new.get(key, [])), name + ' ' + key)
        params = module_parameters(orig)
        require(params == module_parameters(src), 'parameter name or mode: ' + name)
        old_alias = set(old.get('alias', []))
        new_alias = set(new.get('alias', []))
        if name in installed:
            require(not old_alias - new_alias and new_alias - old_alias == EXTRA_ALIASES.get(name, set()),
                    'unexpected bus aliases: ' + name)
        preserved = previous.keys() & current.keys()
        require(all(previous[s] == current[s] for s in preserved), 'shared import CRC: ' + name)
        old_exports = exports(orig)
        require(old_exports.items() <= exports(src).items(), 'lost export or changed CRC: ' + name)
        if name in installed:
            totals['common_imports'] += len(preserved)
            totals['reference_exports'] += len(old_exports)
            totals['parameters'] += len(params)
        details[name] = dict(installed=installed.get(name), added_aliases=len(new_alias - old_alias),
                             removed_aliases=len(old_alias - new_alias),
                             added_imports=len(current.keys() - previous.keys()),
                             removed_imports=len(previous.keys() - current.keys()))
    return dict(reference=len(files), built=len(details), staged=len(names & installed.keys()),
                staged_checks=totals, details=details, firmware_presence_checked=False,
                runtime_verified=False, flashable=False)
