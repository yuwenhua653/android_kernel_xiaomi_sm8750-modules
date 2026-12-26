# SPDX-License-Identifier: GPL-2.0-only
"""Check the R70 observers against their providers and board before staging."""
from pathlib import Path

from verify_annibale_modules import module_info, sections

PROVIDERS = {
    'adsp_sleepmon': ('qcom_glink_smem', 'rproc_qcom_common', 'qcom_q6v5_pas', 'smem'),
    'llcc_perfmon': ('llcc_qcom', 'qcom_aoss'),
}
CONFIG = ('QCOM_ADSP_SLEEPMON', 'QCOM_LLCC_PERFMON', 'QCOM_LLCC', 'QCOM_AOSS_QMP',
          'QTI_DMOF_SCMI')
IMPORTS = {
    'adsp_sleepmon': {'cdev_alloc', 'cdev_del', 'kthread_stop', 'timer_shutdown_sync',
                      'qcom_smem_get', 'rproc_get_by_phandle', 'rproc_put',
                      'qcom_register_ssr_notifier', 'qcom_unregister_ssr_notifier',
                      'register_pm_notifier', 'unregister_pm_notifier',
                      'rpmsg_trysend', 'wait_for_completion_timeout'},
    'llcc_perfmon': {'regmap_read', 'devm_clk_get', 'clk_enable', 'clk_disable',
                     'hrtimer_cancel', 'queue_work_on', 'cancel_work_sync'},
    'llcc_qcom': {'of_platform_populate', 'of_platform_depopulate', 'platform_device_unregister'},
    'qti_dmof_scmi': {'kthread_create_on_cpu', 'kthread_stop', 'kthread_park', 'kthread_unpark',
                      'wakeup_source_register', 'wakeup_source_unregister', 'device_link_add',
                      '__cpuhp_setup_state_cpuslocked', '__cpuhp_remove_state_cpuslocked'},
}


def check_raw_observers(dtb):
    from annibale_fdt import Fdt
    from annibale_llcc import check_llcc
    from annibale_sleepmon import check_sleepmon
    from build_annibale_dt_images import parse_bases

    for blob in parse_bases(dtb).values():
        nodes = Fdt(blob).nodes
        check_sleepmon(nodes)
        check_llcc(nodes, bare=True)


def check_placement(config, plan):
    for symbol in CONFIG:
        prefix = 'CONFIG_' + symbol + '='
        if [s for s in config.splitlines() if s.startswith(prefix)] != [prefix + 'm']:
            raise ValueError('unexpected observer configuration: ' + symbol)
    parts = plan['partitions']
    order = [name for p in ('vendor_boot', 'system_dlkm', 'vendor_dlkm') for name in parts[p]]
    for name, required in PROVIDERS.items():
        if order.count(name) != 1 or name not in parts['vendor_dlkm']:
            raise ValueError('observer misplaced: ' + name)
        for supplier in required:
            if order.count(supplier) != 1 or order.index(supplier) >= order.index(name):
                raise ValueError(name + ': missing or late ' + supplier)


def check_symbols(name, imports):
    missing = IMPORTS[name].difference(imports)
    if missing:
        raise ValueError(name + ': missing lifecycle imports ' + str(sorted(missing)))
    if name == 'adsp_sleepmon' and 'wait_for_completion' in imports:
        raise ValueError('unbounded DSPPM response wait')


def check_observers(config, plan, verification):
    check_placement(config, plan)
    for name in IMPORTS:
        path = Path(verification['modules'][name]['path'])
        stem = 'llcc-qcom' if name == 'llcc_qcom' else name
        if not path.as_posix().endswith('/drivers/soc/qcom/' + stem + '.ko'):
            raise ValueError('unexpected observer provider: ' + name)
        info, refs = module_info(path)
        if info['name'] != [name]:
            raise ValueError('incorrect observer name: ' + name)
        check_symbols(name, refs)
        if name == 'adsp_sleepmon' and b'qcom,adsp-sleepmon\0' not in sections(path).get('.rodata', b''):
            raise ValueError('missing ADSP platform match')
