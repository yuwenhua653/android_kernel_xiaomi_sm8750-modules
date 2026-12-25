# SPDX-License-Identifier: GPL-2.0-only
"""Board resources that cannot be inferred from the module dependency graph."""
from pathlib import Path
import struct

from verify_annibale_modules import module_info

PON = '/soc/pmic-pon-log'
RESET = '/soc/reboot_reason'
PMK = '/soc/qcom,spmi@c42d000/qcom,pmk8550@0'
BANK = PMK + '/sdam@7100'
CELL = BANK + '/restart@48'
LOG0, LOG1 = PMK + '/sdam@7400', PMK + '/sdam@7500'
WLAN = '/soc/qcom,cnss-kiwi@b0000000'
MHI = '/soc/qcom,qrtr-mhi-cnss'
GIC = '/soc/interrupt-controller@16000000'
RESUME = '/soc/show_resume_irqs@16000000'
EARLY = ('qcom_reboot_reason', 'pmic_pon_log')
BUS = ('spmi_pmic_arb', 'qcom_spmi_pmic', 'nvmem_qcom_spmi_sdam')
CONFIG = ('QRTR_MHI', 'MHI_BUS', 'POWER_RESET_QCOM_REBOOT_REASON',
          'QTI_PMIC_PON_LOG', 'QCOM_SHOW_RESUME_IRQ', 'NVMEM_SPMI_SDAM')
IMPORTS = {
    'qrtr_mhi': ('qrtr_endpoint_register', 'qrtr_endpoint_unregister', 'qrtr_endpoint_post',
                 'mhi_queue_skb', 'mhi_queue_is_full', 'mhi_prepare_for_transfer_autoqueue',
                 'mhi_unprepare_from_transfer'),
    'qcom_reboot_reason': ('devm_nvmem_cell_get', 'devm_register_reboot_notifier', 'nvmem_cell_write'),
    'pmic_pon_log': ('devm_nvmem_device_get', 'nvmem_device_read', 'ipc_log_context_destroy'),
    'msm_show_resume_irq': ('register_syscore_ops', 'unregister_syscore_ops', 'platform_get_resource'),
}


def require(test, what):
    if not test:
        raise ValueError('Annibale binding mismatch: ' + what)


def words(*values):
    return struct.pack('>' + 'I' * len(values), *values)


def inspect_board(nodes, active):
    def one(path, compatible):
        found = [p for p, props in nodes.items()
                 if compatible in props.get('compatible', b'').split(b'\0') and active(nodes, p)]
        require(found == [path], path)
        return nodes[path]

    def handle(path):
        ref = nodes.get(path, {}).get('phandle', b'')
        require(len(ref) == 4 and ref not in (words(0), words(0xffffffff))
                and active(nodes, path) and sum(r.get('phandle') == ref for r in nodes.values()) == 1,
                path)
        return ref

    for p, address in ((BANK, 0x7100), (LOG0, 0x7400), (LOG1, 0x7500)):
        require(p in nodes and active(nodes, p) and nodes[p].get('reg') == words(address)
                and nodes[p].get('compatible') == b'qcom,spmi-sdam\0', p)
    reset = one(RESET, b'qcom,reboot-reason')
    require(reset.get('nvmem-cells') == handle(CELL) and
            reset.get('nvmem-cell-names') == b'restart_reason\0' and
            'qcom,no-nvmem-cell-support' not in reset and
            nodes[CELL].get('reg') == words(0x48, 1) and
            nodes[CELL].get('bits') == words(1, 7), 'restart reason bit range')
    pon = one(PON, b'qcom,pmic-pon-log')
    require(pon.get('nvmem') == handle(LOG0) + handle(LOG1)
            and pon.get('nvmem-names') == b'pon_log0\0pon_log1\0'
            and 'qcom,pmic-fault-panic' not in pon, 'PON FIFO')
    gic = one(GIC, b'arm,gic-v3')
    resume = one(RESUME, b'qcom,show-resume-irqs')
    window = words(0x16000000, 0x10000)
    require(gic.get('reg', b'')[:8] == window == resume.get('reg'), 'GIC distributor')
    kiwi = one(WLAN, b'qcom,cnss-kiwi')
    transport = one(MHI, b'qcom,qrtr-mhi')
    require(kiwi.get('reg') == words(0xb0000000, 0x10000)
            and transport.get('qcom,dev-id') == words(0x1107)
            and transport.get('qcom,net-id') == words(1)
            and transport.get('qcom,low-latency') == b'', 'Kiwi IPCR')
    return {'restart_bits': [1, 7], 'pon_banks': 2, 'wifi_pci_device': '0x1107',
            'qrtr_net_id': 1, 'resume_gic_bytes': 65536}


def reject_mutations(nodes, active):
    cases = [(RESET, 'nvmem-cell-names', b'reset\0'), (RESET, 'nvmem-cells', nodes[LOG0]['phandle']),
             (RESET, 'qcom,no-nvmem-cell-support', b''), (CELL, 'bits', words(0, 8)),
             (CELL, 'reg', words(0x49, 1)), (BANK, 'reg', words(0x7400)),
             (LOG0, 'status', b'disabled\0'), (LOG1, 'reg', words(0x7400)),
             (PON, 'nvmem', nodes[LOG1]['phandle'] + nodes[LOG0]['phandle']),
             (PON, 'nvmem-names', b'pon_log\0'), (PON, 'qcom,pmic-fault-panic', b''),
             (RESUME, 'reg', words(0x16000000, 0x100)), (GIC, 'reg', words(0, 0)),
             (WLAN, 'status', b'disabled\0'), (WLAN, 'reg', words(0, 0x10000)),
             (MHI, 'qcom,dev-id', words(0x1103)), (MHI, 'qcom,net-id', words(2)),
             (MHI, 'qcom,low-latency', words(0)), (MHI, 'status', b'disabled\0')]
    for p, key, value in cases:
        try:
            inspect_board({**nodes, p: {**nodes[p], key: value}}, active)
        except ValueError:
            continue
        raise ValueError('unexpected acceptance: ' + p + '/' + key)
    return len(cases)


def check_order(partitions):
    early = partitions['vendor_boot']
    late = partitions['vendor_dlkm']
    for name in (*BUS, *EARLY, 'qrtr'):
        require(early.count(name) == 1, name)
    for name in ('mhi', 'qrtr_mhi', 'cnss2', 'qca_cld3_kiwi_v2', 'msm_show_resume_irq'):
        require(late.count(name) == 1, name)
    require(max(map(early.index, BUS)) < min(map(early.index, EARLY)), 'SDAM providers')
    require(late.index('mhi') < late.index('qrtr_mhi') < late.index('cnss2') <
            late.index('qca_cld3_kiwi_v2'), 'IPCR provider order')


def check_providers(config, plan, verified):
    check_order(plan['partitions'])
    lines = config.splitlines()
    for symbol in CONFIG:
        key = 'CONFIG_' + symbol + '='
        require([line for line in lines if line.startswith(key)] == [key + 'm'], key)
    for name, symbols in IMPORTS.items():
        info, imports = module_info(Path(verified['modules'][name]['path']))
        require(info.get('name') == [name] and set(symbols) <= imports.keys(), name)
