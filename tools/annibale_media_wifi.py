# SPDX-License-Identifier: GPL-2.0-only
"""Check the external display, Q6 notifier and SoftMAC modules before staging."""
from pathlib import Path

from audit_annibale_stock import exports
from verify_annibale_modules import module_info

CONFIG = ('DRM_DP_AUX_BUS', 'SND_SOC_HDMI_CODEC', 'CFG80211', 'MAC80211', 'CRYPTO_LIB_ARC4')
PATHS = {
    'drm_dp_aux_bus': 'drivers/gpu/drm/display/drm_dp_aux_bus.ko',
    'snd_soc_hdmi_codec': 'sound/soc/codecs/snd-soc-hdmi-codec.ko',
    'q6_dlkm': 'qcom/opensource/audio-kernel/dsp/q6_dlkm.ko',
    'mac80211': 'net/mac80211/mac80211.ko',
    'libarc4': 'lib/crypto/libarc4.ko',
}
IMPORTS = {
    'drm_dp_aux_bus': {'bus_register', 'bus_unregister', 'put_device', 'dev_set_name',
                       'device_unregister', 'dev_pm_domain_attach', 'dev_pm_domain_detach'},
    'snd_soc_hdmi_codec': {'__platform_driver_register', 'platform_driver_unregister',
                           'devm_snd_soc_register_component', 'snd_pcm_hw_constraint_eld'},
    'q6_dlkm': {kind + '_notifier_' + action for kind in ('blocking', 'atomic')
                for action in ('call_chain', 'chain_register', 'chain_unregister')},
    'mac80211': {'wiphy_register', 'wiphy_unregister', 'cfg80211_register_netdevice',
                 'cfg80211_unregister_wdev', 'arc4_crypt', 'arc4_setkey'},
    'libarc4': set(),
}
# The non-VM Sun Q6 provider supplies both independent notifier chains.
Q6_EXPORTS = {
    'msm_aud_evt_register_client': 0x0a9108db,
    'msm_aud_evt_unregister_client': 0x13d4f491,
    'msm_aud_evt_notifier_call_chain': 0x7d9f6197,
    'msm_aud_evt_blocking_register_client': 0x3b561262,
    'msm_aud_evt_blocking_unregister_client': 0xdbb129dd,
    'msm_aud_evt_blocking_notifier_call_chain': 0x47870e4e,
}


def check_services(config, plan, verified):
    lines = config.splitlines()
    for option in CONFIG:
        prefix = 'CONFIG_' + option + '='
        if [s for s in lines if s.startswith(prefix)] != [prefix + 'm']:
            raise ValueError('incorrect media or wireless config: ' + option)
    parts = plan['partitions']
    ordered = [name for part in ('vendor_boot', 'system_dlkm', 'vendor_dlkm') for name in parts[part]]
    for name in (*PATHS, 'cfg80211', 'qca_cld3_kiwi_v2', 'hdmi_dlkm'):
        owner = 'system_dlkm' if name == 'libarc4' else 'vendor_dlkm'
        if ordered.count(name) != 1 or name not in parts[owner]:
            raise ValueError('missing or misplaced provider: ' + name)
    if ordered.index('cfg80211') > ordered.index('mac80211'):
        raise ValueError('mac80211 before cfg80211')
    for name, relative in PATHS.items():
        entry = verified['modules'][name]
        path = Path(entry['path'])
        deps = ['cfg80211', 'libarc4'] if name == 'mac80211' else []
        if (not path.as_posix().endswith('/' + relative) or
                sorted(entry['depends']) != deps or entry['softdep']):
            raise ValueError('unexpected source or dependencies: ' + name)
        info, symbols = module_info(path)
        if info['name'] != [name] or not IMPORTS[name].issubset(symbols):
            raise ValueError('wrong module or missing interface: ' + name)
        if name == 'drm_dp_aux_bus':
            # The R71 comparison build used device_register(). New builds
            # must be able to release an initialized device on name failure.
            expected = ({'device_register'} if verified['release'] == '6.6.144-4k-gdfe51c37f885'
                        else {'device_initialize', 'device_add'})
            if symbols.keys() & {'device_initialize', 'device_add', 'device_register'} != expected:
                raise ValueError('wrong AUX endpoint registration')
        if name == 'q6_dlkm' and exports(path) != Q6_EXPORTS:
            raise ValueError('Q6 audio notification ABI mismatch')
        if name == 'mac80211' and not {'ieee80211_register_hw', 'ieee80211_unregister_hw'} <= exports(path).keys():
            raise ValueError('missing SoftMAC provider')
