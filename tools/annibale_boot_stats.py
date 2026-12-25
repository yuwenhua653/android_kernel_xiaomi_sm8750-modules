# SPDX-License-Identifier: GPL-2.0-only
"""Check the Sun boot counter windows and removable suspend/IPC providers."""
from pathlib import Path
import struct

from verify_annibale_modules import module_info

IMEM = '/soc/qcom,msm-imem@14680000'
STATS = IMEM + '/boot_stats@6b0'
COUNTER = '/soc/qcom,mpm2-sleep-counter@c221000'
CONFIG = ('MSM_BOOT_STATS', 'SHOW_SUSPEND_EPOCH', 'QCOM_GLINK_PKT',
          'RPMSG_QCOM_GLINK', 'RPMSG_QCOM_GLINK_SMEM')
BUILTIN = ('TRACEPOINTS', 'ANDROID_VENDOR_HOOKS', 'RPMSG', 'MODULE_UNLOAD')
IMPORTS = {
    'boot_stats': {'of_address_to_resource', 'of_iomap', 'of_device_is_available', 'iounmap'},
    'msm_show_epoch': {'__tracepoint_android_vh_show_suspend_epoch_val',
                       '__tracepoint_android_vh_show_resume_epoch_val',
                       'tracepoint_probe_register', 'tracepoint_probe_unregister',
                       'synchronize_rcu'},
    'glink_pkt': {'qcom_glink_register_signals_cb', 'qcom_glink_rx_done',
                  'qcom_glink_rx_done_supported', '__register_rpmsg_driver',
                  'unregister_rpmsg_driver', 'platform_driver_unregister',
                  'ipc_log_context_destroy', 'rpmsg_trysend', 'synchronize_rcu'},
}


def require(test, detail):
    if not test:
        raise ValueError(detail)


def words(*cells):
    return struct.pack('>' + 'I' * len(cells), *cells)


def check_boot(nodes):
    # of_find_compatible_node() walks even disabled nodes, so reject ambiguous
    # lookup rather than accepting a second node after a disabled first match.
    for path, kind in ((STATS, 'qcom,msm-imem-boot_stats'),
                       (COUNTER, 'qcom,mpm2-sleep-counter')):
        matches = [p for p, node in nodes.items()
                   if kind.encode() in node.get('compatible', b'').split(b'\0')]
        require(matches == [path] and nodes[path].get('compatible') == kind.encode() + b'\0',
                'ambiguous timer binding: ' + kind)
        ancestor = path
        while ancestor:
            require(ancestor in nodes and nodes[ancestor].get('status', b'okay\0')
                    in (b'okay\0', b'ok\0'), 'unavailable timer path: ' + ancestor)
            ancestor = ancestor.rpartition('/')[0]
    imem, stats, counter = nodes[IMEM], nodes[STATS], nodes[COUNTER]
    require(imem.get('compatible') == b'qcom,msm-imem\0'
            and imem.get('reg') == words(0x14680000, 0x1000)
            and imem.get('ranges') == words(0, 0x14680000, 0x1000)
            and imem.get('#address-cells') == imem.get('#size-cells') == words(1),
            'wrong IMEM mapping')
    require(stats.get('reg') == words(0x6b0, 0x20), 'wrong boot counter range')
    require(counter.get('reg') == words(0xc221000, 0x1000)
            and counter.get('clock-frequency') == words(32768), 'wrong MPM sleep timer')
    return {'boot_stats': STATS, 'counter': COUNTER, 'frequency_hz': 32768}


def check_raw_bases(dtb):
    from annibale_fdt import Fdt, cells
    from annibale_ipc import inspect_ipc
    from build_annibale_dt_images import parse_bases

    for blob in parse_bases(dtb).values():
        tree = Fdt(blob)
        check_boot(tree.nodes)
        inspect_ipc(tree, cells)


def check_imports(name, symbols):
    require(IMPORTS[name] <= symbols, name + ': missing lifecycle or device access symbols')
    if name == 'glink_pkt':
        require(not (symbols & {'vm_insert_page', 'zap_vma_ptes'}),
                'glink_pkt: unexpected direct intent mapping')


def check_config(text):
    lines = text.splitlines()
    for group, value in ((CONFIG, 'm'), (BUILTIN, 'y')):
        for key in group:
            prefix = 'CONFIG_' + key + '='
            require([line for line in lines if line.startswith(prefix)] == [prefix + value],
                    'wrong Kconfig state: ' + key)


def check_stage(config, plan, verification):
    check_config(config)
    for name in IMPORTS:
        require(plan['partitions']['vendor_dlkm'].count(name) == 1,
                'expected one late provider: ' + name)
        info, imports = module_info(Path(verification['modules'][name]['path']))
        require(info.get('name') == [name], name + ': wrong ELF provider')
        check_imports(name, imports.keys())
