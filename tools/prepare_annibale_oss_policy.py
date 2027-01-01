#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Extend the normal Annibale native plan with reviewed OSS board and service modules."""
import argparse
import copy
import json
from pathlib import Path

from annibale_services import BUILD_ONLY, EARLY_SERVICES, LATE_SERVICES, OS4_SERVICES, SERVICE_DEPS


PROFILE = 'annibale-oss-power'
STOCK_LISTS = {
    'vendor_boot': (150, 150, '5aa2631dc44beaed4b63173b0768ff01b555aff8bc1ebc6196532dc0fa1e0ade'),
    'vendor_dlkm': (547, 385, '058cefcf7e22b047fda8ca08c94007bd18944296bdbf1a3de58ebb3c778fb2c8'),
}
# Both reference images select these at first stage. The enabled nodes below
# also occur in the native Sun/Sunp board compositions.
EARLY_BOARD = {
    'qcom_reboot_reason': 'The PMK8550 SDAM restart reason cell is required before late init.',
    'pmic_pon_log': 'The two PMK8550 PON FIFO banks are read during first stage.',
    'bcl_pmic5': 'Two enabled PMIC BCL sensors feed battery-current and voltage thermal zones.',
    'cpu_hotplug': 'Eight CPU cooling devices feed the Sun thermal cooling maps.',
    'cpucp_fast': 'The scheduler consumes the enabled CPUCP fast mailbox for its policy CPUs.',
    'gic_intr_routing': 'The interrupt router describes both CPU classes for GIC affinity.',
    'mem_buf': 'The memory-buffer driver binds the message-queue node for trusted_vm and oem_vm.',
    'mem_buf_msgq': 'The selected memory-buffer driver imports this Gunyah message-queue provider.',
    'qrtr': 'The Gunyah QRTR transport for both VM endpoints imports this socket core.',
    'qrtr_gunyah': 'The board enables Gunyah QRTR for both the trusted UI and OEM VM peers.',
    'rtc_pm8xxx': 'The PMK8550 RTC supplies the hardware clock and alarm interrupt.',
}
# OS4.0.6 normal first-stage closure: annibale-r42-validation.json. The paired
# AOSP module list below also places every one of these in vendor_boot.
EARLY = (
    'bootinfo', 'boottime', 'hwid', 'kshrink_slabd', 'lz4asm', 'mi_rmap_efficiency',
    'mi_ubt', 'miev', 'ntsync', 'printk_enhance', 'sched_penalty', 'zram', 'zsmalloc',
) + tuple(EARLY_BOARD) + EARLY_SERVICES
# The loader can process both post requests before advancing modules.load.
# Bring up their external suppliers before the requester. WALT itself must
# follow sched_penalty and precede msm_performance through its ELF imports.
SCHED_SUPPLIERS = ('socinfo', 'qcom_pmu_lib')
# Same-name full MCA outputs present in the reference vendor normal load list.
# Hardware-specific alternatives with different names need a separate review.
MCA = (
    'bq27z561', 'charger_partition', 'hl7603', 'mca_adsp_glink',
    'mca_basic_wireless', 'mca_bmd', 'mca_buckchg_jeita',
    'mca_business_battery_comp', 'mca_business_charger_comp', 'mca_business_misc_comp',
    'mca_charge_interface', 'mca_charge_mievent', 'mca_charger_thermal',
    'mca_common', 'mca_connector_antiburn', 'mca_event', 'mca_hwid',
    'mca_ibat_ocp_monitor', 'mca_log', 'mca_lpd_detect', 'mca_parse_dts',
    'mca_path_control', 'mca_pd_auth', 'mca_platform_base', 'mca_platform_bc12_class',
    'mca_platform_buckchg_class', 'mca_platform_cp_class', 'mca_platform_fg_ic_ops',
    'mca_platform_loadsw_class', 'mca_platform_wireless_class', 'mca_protocol_class',
    'mca_protocol_pd_class', 'mca_protocol_qc_class', 'mca_qcom_panel', 'mca_qcom_smem',
    'mca_qcom_subpmic_proxy', 'mca_qcom_sysfs', 'mca_quick_wireless',
    'mca_smart_charge', 'mca_soc_limit', 'mca_strategy_buckchg', 'mca_strategy_class',
    'mca_strategy_fg_class', 'mca_strategy_fg_comp', 'mca_strategy_quickchg',
    'mca_sysfs', 'mca_ut_test', 'mca_vbat_ovp_monitor', 'mca_wireless_revchg', 'mca_workqueue',
    'qcom_adsp_pd_protocol',
)
PUMP_PATH = 'drivers/power/supply/mca-oss/mca_hardware_ic/charge_pump_ic/sc8581/sc8581.ko'
# Both normal vendor_dlkm lists request these. Several dependencies are
# DT or RPMsg relationships and do not appear in ELF symbol imports.
# These are terminal readers/voters. Only the standard Qualcomm paths are
# qualified here, without the OEM MIST callbacks or an older CPUSS driver.
MONITORS = {
    'qcom_cpuss_sleep_stats_v4': (),
    'memlat': ('qcom_scmi_client', 'cpu_phys_log_map', 'qcom_dcvs', 'qcom_pmu_lib'),
    'bwmon': ('qcom_dcvs', 'sched_walt'),
}
MONITOR_CONFLICTS = {'mist', 'qcom_cpuss_sleep_stats'}
MONITOR_CONFIG = (
    'QCOM_CPUSS_SLEEP_STATS_V4', 'QCOM_MEMLAT', 'QCOM_BWMON', 'QCOM_CPU_PHYS_LOG_MAP',
    'QCOM_DCVS', 'QCOM_DCVS_FP', 'QCOM_PMU_LIB', 'QCOM_LLCC_PMU', 'SCHED_WALT',
    'QTI_QCOM_SCMI_CLIENT', 'QTI_SCMI_VENDOR_PROTOCOL',
)
# mac80211 uses the GKI copy of libarc4 in system_dlkm. Keep it out of
# vendor_dlkm and let the existing system loader satisfy the dependency.
SYSTEM = {'libarc4': 'GKI helper for mac80211, present in the OS4.0.6 system_dlkm image.'}
BOARD_LATE = {
    'glink_pkt': '17 ADSP, CDSP and modem packet ports including both IMS subscriptions.',
    'boot_stats': 'Read the bootloader IMEM counters and the 32768 Hz MPM sleep counter.',
    'msm_show_epoch': 'Record matched suspend and resume epoch points using Android hooks.',
    'qti_fixed_regulator': 'Annibale uses a GPIO-free, self-referencing AVDD proxy.',
    'qrtr_mhi': 'The Kiwi WLAN controller uses the MHI IPCR channel for QRTR.',
    'msm_show_resume_irq': 'The GIC resume diagnostic is present in both late load lists.',
    'xhci_sideband': 'Secondary xHCI interrupter support for USB audio offload.',
    'snd_usb_audio_qmi': 'USB audio stream 11 and interrupter 2 on the apps SMMU.',
    'qti_glink_adc': 'Two GLINK SMB clients with three ADC channels each.',
    'hwmon': 'Hardware monitoring core for PMD802x display current reporting.',
    'qti_amoled_ecm': 'PMD802x display current monitor with three PMK8550 SDAMs.',
    'leds_qcom_lpg': 'PMK8550 and PM8550 PWM providers including LPG and LUT memory.',
    'qcom_rng': 'Qualcomm TRNG registered by the standard Linux driver.',
    'hdmi_dlkm': 'External display audio receive codec under msm-ext-disp.',
    'smp2p_sleepstate': 'SMP2P sleep state notification from the ADSP.',
    'qsee_ipc_irq_bridge': 'SPSS event ports and restart notifications.',
    'qcom_cpuss_sleep_stats_v4': 'The sole active CPUSS statistics window uses the v4 counter map.',
    'memlat': 'Three Sun memory latency groups consume the CPU PMU and DCVS providers.',
    'bwmon': 'Two enabled Sun bandwidth monitors share an IRQ and vote through DCVS.',
    'bcl_soc': 'The socd zone monitors battery depletion through PMIH010X.',
    'qti_qmi_sensor_v2': 'Seven modem QMI channels back the SDR and mmWave zones.',
    'qti_qmi_cdev': 'QMI cooling clients use the CDSP and modem services.',
    'reboot_mode': 'Reboot-mode framework required by PMK8550 PON.',
    'qcom_pon': 'The PON parent enumerates the four enabled key and bark children.',
    'smp2p': 'ADSP, CDSP, modem and SOCCP use SMP2P interrupt and stop signals.',
    'qrtr_smd': 'Transport for the three IPCRTR channels on the GLINK edges.',
    'cdsprm': 'Resource manager on the CDSP GLINK edge.',
    'ir_spi': 'Annibale IR transmitter at chip select 0 on the GENI SPI bus.',
    'xiaomi_wifi_gpio': 'Board Wi-Fi SAR input. The driver retains its country and HWID checks.',
    'qti_userspace_cdev': 'The display-fps cooling maps use the userspace cooling device.',
    'adsp_sleepmon': 'Observe ADSP sleep statistics with the board panic flags left unset.',
    'llcc_perfmon': 'Expose on-demand LLCC counters without enabling sampling or cache policy.',
    'drm_dp_aux_bus': 'Register the DP AUX endpoint bus used by display bridge clients.',
    'snd_soc_hdmi_codec': 'Platform HDMI codec, separate from the Qualcomm external display receiver.',
    'q6_dlkm': 'Provide the atomic and blocking Q6 audio event notifier chains.',
    'mac80211': 'SoftMAC services alongside the existing Kiwi WLAN stack.',
}
# Already selected by the multimedia consumers in both base plans.
# The shared first-stage references place their clock providers in vendor_boot.
MEDIA_CLOCKS = {
    'camcc_sun': ('clk_rpmh', 'rpmh_regulator', 'gcc_sun', 'crm_v2'),
    'cambistmclkcc_sun': ('clk_rpmh', 'rpmh_regulator', 'gcc_sun'),
    'evacc_sun': ('clk_rpmh', 'rpmh_regulator', 'gcc_sun'),
    'videocc_sun': ('clk_rpmh', 'rpmh_regulator', 'gcc_sun'),
}
# Display is already early. Register CRM before the controller's first rate
# votes. The CRM node's own MDSS AHB clock still comes from DISP_CC.
CLOCK_PROVIDERS = {
    **MEDIA_CLOCKS,
    'dispcc_sun': ('clk_rpmh', 'rpmh_regulator', 'gcc_sun', 'crm_v2'),
}
BOARD_IMPORTS = {
    **{name: ('clk_qcom',) for name in CLOCK_PROVIDERS},
    'mac80211': ('cfg80211', 'libarc4'),
    'adsp_sleepmon': ('rproc_qcom_common', 'qcom_q6v5_pas', 'smem'),
    'glink_pkt': ('qcom_ipc_logging', 'qcom_glink'),
    'qti_fixed_regulator': ('proxy_consumer', 'debug_regulator'),
    'qrtr_mhi': ('mhi', 'qrtr'),
    'pmic_pon_log': ('qcom_ipc_logging',),
    'snd_usb_audio_qmi': ('qmi_helpers', 'qcom_ipc_logging', 'xhci_sideband'),
    'qti_glink_adc': ('qti_pmic_glink',),
    'qti_amoled_ecm': ('hwmon', 'panel_event_notifier'),
    'hdmi_dlkm': ('msm_ext_display',),
    'qsee_ipc_irq_bridge': ('qcom_ipc_logging', 'rproc_qcom_common'),
    **MONITORS,
    'qti_qmi_sensor_v2': ('qmi_helpers',),
    'qti_qmi_cdev': ('qmi_helpers',),
    'qcom_pon': ('reboot_mode',),
    'smp2p': ('qcom_ipc_logging', 'smem'),
    'qrtr_smd': ('qrtr', 'qcom_glink'),
    'xiaomi_wifi_gpio': ('hwid',),
    'synx_driver': ('msm_hw_fence', 'ipclite'),
}
LATE = ('cameralog', 'cameramsger', 'hardwareinfo', 'mi_cam', 'mi_fp', 'mi_thermal_interface',
        'sc8581', 'sdca_registers_dlkm') + MCA + LATE_SERVICES + tuple(BOARD_LATE)
BOARD_COMPATIBLES = {'llcc_perfmon': 'qcom,llcc-perfmon',
                     **{name: 'qcom,sun-' + name.removesuffix('_sun') for name in CLOCK_PROVIDERS},
                     'glink_pkt': 'qcom,glinkpkt',
                     'qti_fixed_regulator': 'qti-regulator-fixed',
                     'pmic_pon_log': 'qcom,pmic-pon-log',
                     'qcom_reboot_reason': 'qcom,reboot-reason',
                     'msm_show_resume_irq': 'qcom,show-resume-irqs',
                     'snd_usb_audio_qmi': 'qcom,usb-audio-qmi-dev',
                     'qti_glink_adc': 'qcom,glink-adc', 'qcom_rng': 'qcom,trng',
                     'hdmi_dlkm': 'qcom,msm-ext-disp-audio-codec-rx',
                     'leds_qcom_lpg': 'qcom,pmk8550-pwm',
                     'bcl_soc': 'qcom,msm-bcl-soc',
                     'qcom_pon': 'qcom,pm8998-pon', 'smp2p': 'qcom,smp2p',
                     'cdsprm': 'qcom,msm-cdsprm-rpmsg', 'ir_spi': 'ir-spi',
                     'xiaomi_wifi_gpio': 'xiaomi,xiaomi-wifi',
                     'frpc_adsprpc': 'qcom,fastrpc', 'msm_mmrm': 'qcom,msm-mmrm',
                     'smem_mailbox': 'qcom,smem_mailbox', 'ipclite': 'qcom,ipclite',
                     'sc8581': 'sc8585_master', 'bcl_pmic5': 'qcom,pm8550-bcl-v5',
                     'rtc_pm8xxx': 'qcom,pmk8350-rtc', 'gic_intr_routing': 'qcom,gic-intr-routing',
                     'cpucp_fast': 'qcom,cpucp_fast', 'qrtr_gunyah': 'qcom,qrtr-gunyah'}
SUPPLIERS = {
    'llcc_perfmon': ('llcc_qcom', 'LLCC parent provides the register windows.'),
    'adsp_sleepmon': ('qcom_glink_smem', 'ADSP reports sleep data over the GLINK RPMSG edge.'),
    'glink_pkt': ('qcom_glink_smem', 'Packet channels use the remote GLINK SMEM transport.'),
    'msm_drm': ('qti_fixed_regulator', 'Register the display regulator proxy before DRM.'),
    'cnss2': ('qrtr_mhi', 'Bind the IPCR transport before CNSS starts Kiwi firmware discovery.'),
    'qcom_reboot_reason': ('nvmem_qcom_spmi_sdam', 'Use the 0x7100 SDAM restart cell.'),
    'pmic_pon_log': ('nvmem_qcom_spmi_sdam', 'The PON log spans 0x7400 and 0x7500.'),
    'qsee_ipc_irq_bridge': ('qcom_spss', 'Bind the event bridge after its remote processor.'),
    'smp2p_sleepstate': ('smp2p', 'SMP2P must publish its incoming IRQ and SMEM state.'),
    'snd_usb_audio_qmi': ('arm_smmu', 'The offload context attaches to the apps SMMU.'),
    'dwc3_msm': ('snd_usb_audio_qmi', 'Register the offload callbacks before host enumeration.'),
    'qti_amoled_ecm': ('nvmem_qcom_spmi_sdam', 'SDAM 0x7c, 0x7d and 0x98 precede ECM.'),
    'leds_qcom_lpg': ('nvmem_qcom_spmi_sdam', 'LPG and LUT memory use SDAM 0x84 and 0x85.'),
    'mi_memory': ('ufs_qcom', 'Read standard UFS descriptors from the bound Qualcomm host.'),
    'bcl_soc': ('mca_business_battery_comp', 'Sample the MCA battery after its supply driver registers.'),
    'qti_qmi_sensor_v2': ('qrtr_smd', 'The modem sensor service is on the IPCRTR transport.'),
    'qti_qmi_cdev': ('qrtr_smd', 'The CDSP and modem cooling services use IPCRTR.'),
    'qcom_pon': ('qcom_spmi_pmic', 'PMK8550 PON needs its parent regmap.'),
    'pm8941_pwrkey': ('qcom_pon', 'PON populates the power and resin key devices.'),
    'smp2p': ('qcom_ipcc', 'SMP2P signals use IPCC mailboxes and interrupts.'),
    'qcom_q6v5_pas': ('smp2p', 'Remote processors resolve SMP2P stop and IRQ signals.'),
    'smem_mailbox': ('smp2p', 'The SUN mailbox refers to SMP2P modem states.'),
    'ipam': ('smp2p', 'The IPA modem handshake consumes SMP2P state.'),
    'qrtr_smd': ('qcom_glink_smem', 'IPCRTR uses the shared-memory GLINK transport.'),
    'cdsprm': ('qcom_glink_smem', 'The CDSP resource manager uses GLINK.'),
    'qti_userspace_cdev': ('qti_thermal_vendor_hooks', 'Register the display cooler after thermal hooks.'),
    'ir_spi': ('spi_msm_geni', 'The IR device needs the GENI SPI controller.'),
    'xiaomi_wifi_gpio': ('pinctrl_sun', 'The board SAR input uses TLMM GPIO 79.'),
    'mi_fp': ('msm_drm', 'The fingerprint consumer resolves its panel phandle.'),
    'mca_qcom_panel': ('msm_drm', 'The MCA panel consumer resolves the registered DRM panel.'),
    'bq27z561': ('i2c_msm_geni', 'annibale-charger-common.dtsi places BQ27Z561 on qupv3_se5_i2c.'),
    'hl7603': ('i2c_msm_geni', 'annibale-charger-common.dtsi places HL7603 on qupv3_se6_i2c.'),
    'sc8581': ('i2c_msm_geni', 'Annibale enables sc8585_master@6e on qupv3_se5_i2c.'),
    'bcl_pmic5': ('qcom_spmi_pmic', 'The BCL thermal sensors are PMIC children on the SPMI bus.'),
    'rtc_pm8xxx': ('qcom_spmi_pmic', 'The board RTC is a child of the PMK8550 SPMI PMIC.'),
    'cpucp_fast': ('qcom_cpucp', 'The CPUCP fast scheduler channel references the CPUCP mailbox.'),
}


def extend(policy, *, os4_services=False, os4_connectivity=False):
    if (policy.get('profile') != 'native-source-qualification'
            or policy.get('boot_mode') != 'normal' or policy.get('complete_device') is not False
            or policy.get('spu_profile') != 'annibale-sun-spss'
            or policy.get('audio_variant') not in ('tfa', 'sia')):
        raise ValueError('expected the normal native TFA/SIA SPU qualification policy')
    reference = policy.get('reference', {})
    if (reference.get('hyperos') != 'OS4.0.6.0.XPKCNXM'
            or any(reference.get('stock_load_sha256', {}).get(part) != digest
                   for part, (_, _, digest) in STOCK_LISTS.items())):
        raise ValueError('unexpected HyperOS reference for the reviewed normal load lists')
    additions = set(EARLY + LATE) | SYSTEM.keys() | OS4_SERVICES.keys() | BUILD_ONLY
    if ('oss_profile' in policy or 'os4_services' in policy or 'system_connectivity' in policy or
            additions.intersection(policy['roots'])
            or any(o['name'].replace('-', '_') in additions for o in policy['ownership'])):
        raise ValueError('OSS module already selected or owned')
    result = copy.deepcopy(policy)
    # Both reference ramdisks contain this module, although only the late
    # load lists name it explicitly. Keep one provider for both phases.
    perf = [o for o in result['ownership'] if o['name'].replace('-', '_') == 'msm_performance']
    if (len(perf) != 1 or perf[0]['partition'] != 'vendor_dlkm' or perf[0]['source'] != 'source-build'
            or any(n.replace('-', '_') in ('sched_penalty', 'msm_performance')
                   for n in (*result['roots'], *result['board_requires']))):
        raise ValueError('unexpected base scheduler policy')
    perf[0].update(partition='vendor_boot',
                   reason='Make the sched_penalty post dependency available in the first-stage ramdisk.')
    result['board_requires']['sched_penalty'] = {
        'modules': list(SCHED_SUPPLIERS),
        'reason': 'Load SoC information and PMU support before the WALT and MSM performance post requests.'}
    for name, providers in CLOCK_PROVIDERS.items():
        matches = [o for o in result['ownership'] if o['name'].replace('-', '_') == name]
        partition = 'vendor_dlkm' if name in MEDIA_CLOCKS else 'vendor_boot'
        if (len(matches) != 1 or matches[0]['partition'] != partition
                or matches[0]['source'] != 'source-build' or name in result['board_requires']):
            raise ValueError('unexpected base media clock policy: ' + name)
        if name in MEDIA_CLOCKS:
            matches[0].update(partition='vendor_boot',
                              reason='Sun media clock in both normal first-stage reference lists.')
        result['board_requires'][name] = {
            'modules': list(providers),
            'reason': 'Register RPMh clocks and supplies and the GCC bus clock first.'
                      + (' Camera clock rates also use the camera CRM.' if name == 'camcc_sun' else '')
                      + (' Display rate votes use the display CRM.' if name == 'dispcc_sun' else '')}
    result['oss_profile'] = PROFILE
    result['scope'] += '; source-built early services, fingerprint, camera, audio and full MCA subset, CPUSS v4 and DCVS monitors; runtime unverified'
    result['reference']['oss_placement'] = {
        'repository': 'xiaomi-annibale/android_device_xiaomi_annibale-kernel',
        'commit': 'df318c6b1c81e17d4fdc0fc9333c00c4d90e928a',
        'modules/vendor_boot/modules.load': '5b75079c46079f7b7e2761f0b709b387735ee46c0402743e3f0141154c58f754',
        'modules/vendor_dlkm/modules.load': '1038589999118f20c0c21336eb6e0485a5d1e683f261619d145694762dbe8573',
        'aosp_list_counts': {'vendor_boot': {'entries': 143, 'unique_modules': 143},
                             'vendor_dlkm': {'entries': 546, 'unique_modules': 384}},
        'hyperos_normal_load_lists': {p: {'entries': count, 'unique_modules': unique, 'sha256': digest}
                                     for p, (count, unique, digest) in STOCK_LISTS.items()},
        'comparison': ('The shared same-name vendor_boot and vendor_dlkm roots occur '
                       'in the corresponding normal modules.load in both references, after '
                       'removing the .ko suffix and normalizing hyphens to underscores.'),
        'charge_pump': {'reference_module': 'sc8581_sy6541', 'source_module': 'sc8581',
                        'compatible': 'sc8585_master', 'address': '0x6e',
                        'scope': 'SC8585 master candidate with a chip-ID check; SY6541 unqualified.'},
    }
    reasons = dict(EARLY_BOARD, **BOARD_LATE, **SYSTEM, sc8581='The source module matches the enabled sc8585_master node.')
    for partition, names in (('vendor_boot', EARLY), ('system_dlkm', SYSTEM), ('vendor_dlkm', LATE)):
        result['roots'].extend(names)
        result['ownership'].extend({'name': n, 'source': 'source-build', 'partition': partition,
                                    'reason': reasons.get(n, 'Reviewed normal placement in both Annibale load lists.')}
                                   for n in names)
    if os4_services:
        result['os4_services'] = True
        result['reference']['oss_placement']['os4_only'] = dict(OS4_SERVICES)
        result['roots'].extend(OS4_SERVICES)
        result['ownership'].extend({
            'name': name, 'source': 'source-build', 'partition': partition,
            'reason': 'Selected only in the reviewed HyperOS 4 normal load list.'
        } for name, partition in OS4_SERVICES.items())
    if os4_connectivity:
        from annibale_system_dlkm import add_connectivity
        add_connectivity(result)
    result['board_requires']['llcc_perfmon'] = {
        'modules': ['qcom_aoss'], 'reason': 'The QDSS clock comes from AOSS.'}
    result['board_requires']['glink_pkt'] = {
        'modules': ['qcom_q6v5_pas'], 'reason': 'Register DSP and modem processors first.'}
    for name in ('qcom_reboot_reason', 'pmic_pon_log'):
        result['board_requires'][name] = {
            'modules': ['spmi_pmic_arb', 'qcom_spmi_pmic'],
            'reason': 'Register the SPMI bus and PMIC before reading the SDAMs.'}
    for consumer, (supplier, reason) in SUPPLIERS.items():
        rule = result['board_requires'].setdefault(consumer, {'modules': [], 'reason': ''})
        if supplier not in rule['modules']:
            rule['modules'].append(supplier)
        rule['reason'] = (rule['reason'] + ' ' + reason).strip()
    return result


def check_monitor_config(policy, config):
    """Apply only to the common and OS4 OSS plans, never to native or SPU-only stages."""
    if policy.get('oss_profile') != PROFILE:
        return
    lines = config.splitlines()
    for symbol in MONITOR_CONFIG:
        key = 'CONFIG_' + symbol + '='
        if [row for row in lines if row.startswith(key)] != [key + 'm']:
            raise ValueError(f'expected modular monitor configuration {key}m')
    if 'CONFIG_QCOM_CPUSS_SLEEP_STATS=y' in lines:
        raise ValueError('conflicting built-in legacy CPUSS statistics driver')


def check_monitor_plan(modules, owners, builtins):
    if (MONITOR_CONFLICTS & owners.keys() or
            (MONITOR_CONFLICTS | MONITORS.keys()).intersection(builtins)):
        raise ValueError('conflicting monitor provider')
    for name, providers in MONITORS.items():
        if owners.get(name) != 'vendor_dlkm' or any(owners.get(p) != 'vendor_boot' for p in providers):
            raise ValueError('unexpected monitor or early provider placement: ' + name)
        entry = modules.get(name, {})
        soft = ['pre: qcom_scmi_client'] if name == 'memlat' else []
        if sorted(entry.get('depends', ())) != sorted(providers) or entry.get('softdep') != soft:
            raise ValueError('unexpected monitor dependencies: ' + name)
        subdir = 'dcvs/' if name in ('memlat', 'bwmon') else ''
        expected = '/drivers/soc/qcom/' + subdir + name + '.ko'
        if not Path(entry.get('path', '')).as_posix().endswith(expected):
            raise ValueError('unexpected monitor source: ' + name)


def check_scheduler_plan(modules, owners, board, builtins):
    from plan_annibale_modules import softdeps

    # name: source output, hard dependencies, soft pre, soft post
    expected = {
        'sched_penalty': ('kernel/sched/walt/sched-penalty.ko', [], [], ['msm_performance', 'sched_walt']),
        'sched_walt': ('kernel/sched/walt/sched-walt.ko', ['socinfo'], ['socinfo'], []),
        'msm_performance': ('drivers/soc/qcom/msm_performance.ko', ['qcom_pmu_lib', 'sched_walt'], [], []),
    }
    for name in (*expected, *SCHED_SUPPLIERS):
        if owners.get(name) != 'vendor_boot' or name in builtins:
            raise ValueError('misplaced first-stage scheduler module: ' + name)
    if sorted(board.get('sched_penalty', ())) != sorted(SCHED_SUPPLIERS):
        raise ValueError('unexpected sched_penalty board suppliers')
    for name, (path, hard, pre, post) in expected.items():
        entry = modules.get(name, {})
        if not Path(entry.get('path', '')).as_posix().endswith('/' + path):
            raise ValueError('unexpected scheduler source: ' + name)
        soft = softdeps(entry.get('softdep', ()))
        if (sorted(entry.get('depends', ())) != hard
                or sorted(soft['pre']) != pre or sorted(soft['post']) != post):
            raise ValueError('unexpected scheduler dependencies: ' + name)


def check_early_softdeps(modules, owners):
    from plan_annibale_modules import softdeps

    # A late post target passes ordinary topological ordering but cannot be
    # loaded from the ramdisk. Pre dependencies already have stage checks.
    for name, partition in owners.items():
        if partition == 'vendor_boot':
            for target in softdeps(modules.get(name, {}).get('softdep', ()))['post']:
                if owners.get(target) != 'vendor_boot':
                    raise ValueError(f'{name}: first-stage post dependency unavailable: {target}')


def check_oss_plan(policy, modules, owners, board, builtins=()):
    # Legacy normal plans have no oss_profile. They can still resolve a
    # hard or soft dependency against the full set of freshly built ELFs.
    if 'mitee_dlkm' in owners or 'mitee_dlkm' in builtins:
        raise ValueError('mitee_dlkm is build-only')
    if 'oss_profile' not in policy:
        if 'os4_services' in policy or 'system_connectivity' in policy:
            raise ValueError('OS4 services require a reviewed OSS profile')
        return
    if policy['oss_profile'] != PROFILE:
        raise ValueError('unknown Annibale OSS profile')
    if 'sc8581_sy6541' in owners or 'sc8581_sy6541' in builtins:
        raise ValueError('conflicting providers for the Annibale SC8585 master')
    for partition, names in (('vendor_boot', EARLY), ('system_dlkm', SYSTEM), ('vendor_dlkm', LATE)):
        for name in names:
            if owners.get(name) != partition:
                raise ValueError(f'{name}: OSS profile requires {partition} ownership')
    for name in MCA:
        if '/drivers/power/supply/mca-oss/' not in Path(modules[name]['path']).as_posix():
            raise ValueError(f'{name}: expected module from the full MCA source build')
    if not Path(modules['sc8581']['path']).as_posix().endswith('/' + PUMP_PATH):
        raise ValueError('sc8581: expected the full MCA charge-pump source module')
    for consumer, provider in (('mi_cam', 'sched_walt'), ('lpass_cdc_dlkm', 'typec_analog_acc_dlkm'),
                               ('typec_analog_acc_dlkm', 'ucsi_qti_glink'), ('hardwareinfo', 'minidump'),
                               ('mi_thermal_interface', 'panel_event_notifier'),
                               ('mi_thermal_interface', 'mca_event'), ('mi_thermal_interface', 'mca_smart_charge'),
                               ('nxp_nci', 'smcinvoke_dlkm'), ('wcd9378_dlkm', 'sdca_registers_dlkm')):
        if provider not in modules.get(consumer, {}).get('depends', ()):
            raise ValueError(f'{consumer}: expected ELF dependency on {provider}')
    for consumer, providers in {**SERVICE_DEPS, **BOARD_IMPORTS}.items():
        for provider in providers:
            if provider not in modules.get(consumer, {}).get('depends', ()):
                raise ValueError(f'{consumer}: expected ELF dependency on {provider}')
    for name, providers in CLOCK_PROVIDERS.items():
        if any(owners.get(item) != 'vendor_boot' for item in (name, 'clk_qcom', *providers)):
            raise ValueError('misplaced first-stage media clock or supplier: ' + name)
        if not set(providers).issubset(board.get(name, ())):
            raise ValueError('missing media clock supplier: ' + name)
    if 'qcom_aoss' not in board.get('llcc_perfmon', ()):
        raise ValueError('llcc_perfmon: missing OSS board supplier qcom_aoss')
    if 'qcom_q6v5_pas' not in board.get('glink_pkt', ()):
        raise ValueError('glink_pkt: missing OSS board supplier qcom_q6v5_pas')
    check_monitor_plan(modules, owners, builtins)
    check_scheduler_plan(modules, owners, board, builtins)
    check_early_softdeps(modules, owners)
    check_service_placement(policy, owners, builtins)
    from annibale_system_dlkm import check_connectivity
    check_connectivity(policy, modules, owners, builtins)
    if owners.get('typec_analog_acc_dlkm') != 'vendor_dlkm':
        raise ValueError('typec_analog_acc_dlkm: OSS profile requires vendor_dlkm ownership')
    alternatives = {'aw882xx_dlkm', 'fs19xx_dlkm', 'cs35l43_dlkm', 'tas25xx_dlkm'}
    if alternatives.intersection(owners):
        raise ValueError('unexpected alternative amplifier in the TFA/SIA hardware profile')
    for consumer, (supplier, _) in SUPPLIERS.items():
        if supplier not in board.get(consumer, ()):
            raise ValueError(f'{consumer}: missing OSS board supplier {supplier}')


def check_service_placement(policy, owners, builtins=()):
    extra = policy.get('os4_services', False)
    reserved = set(OS4_SERVICES) | BUILD_ONLY
    if type(extra) is not bool or reserved.intersection(builtins):
        raise ValueError('invalid OS4 service selection or built-in conflict')
    recorded = policy['reference']['oss_placement'].get('os4_only', {})
    expected = OS4_SERVICES if extra else {}
    if recorded != expected or any(owners.get(n) != expected.get(n) for n in reserved):
        raise ValueError('missing, misplaced or unselected service in the ROM plan')


def alias_record(name, aliases):
    alias = check_board_alias({'oss_profile': PROFILE}, name, aliases)
    if not alias:
        return {}
    kind = alias.partition(':')[0]
    if kind not in ('of', 'rpmsg', 'mhi', 'platform'):
        raise ValueError('unknown module alias bus: ' + kind)
    return {'board_' + kind + '_alias': alias}


def check_board_alias(policy, name, aliases):
    if policy.get('oss_profile') == PROFILE and name == 'snd_soc_hdmi_codec':
        alias = 'platform:hdmi-audio-codec'
        if alias not in aliases:
            raise ValueError('snd_soc_hdmi_codec: missing platform alias')
        return alias
    if policy.get('oss_profile') == PROFILE and name == 'qrtr_mhi':
        if 'mhi:IPCR' not in aliases:
            raise ValueError('qrtr_mhi: staged ELF lacks MHI IPCR alias')
        return 'mhi:IPCR'
    if policy.get('oss_profile') == PROFILE and name == 'qrtr_smd':
        if 'rpmsg:IPCRTR' not in aliases:
            raise ValueError('qrtr_smd: staged ELF lacks RPMsg IPCRTR alias')
        return 'rpmsg:IPCRTR'
    if policy.get('oss_profile') == PROFILE and name == 'leds_qcom_lpg':
        if 'of:N*T*Cqcom,pm8350c-pwm' not in aliases:
            raise ValueError('leds_qcom_lpg: missing second PWM provider')
    if policy.get('oss_profile') == PROFILE and name in BOARD_COMPATIBLES:
        alias = 'of:N*T*C' + BOARD_COMPATIBLES[name]
        if alias not in aliases:
            raise ValueError(f'{name}: staged ELF lacks board alias {alias}')
        if name in MEDIA_CLOCKS and name != 'camcc_sun' and alias + '-v2' not in aliases:
            raise ValueError(f'{name}: staged ELF lacks board alias {alias}-v2')
        if name == 'dispcc_sun' and alias + '_mx' not in aliases:
            raise ValueError(f'{name}: staged ELF lacks board alias {alias}_mx')
        return alias


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--os4-services', action='store_true',
                        help='add OS4-only early readahead and passive network accounting')
    parser.add_argument('--os4-connectivity', action='store_true',
                        help='add the reviewed system_dlkm subset with --os4-services')
    args = parser.parse_args()
    result = extend(json.loads(args.base.read_text()), os4_services=args.os4_services,
                    os4_connectivity=args.os4_connectivity)
    with args.output.open('x', encoding='utf-8') as out:
        json.dump(result, out, indent=2)
        out.write('\n')


if __name__ == '__main__':
    main()
