# Redmi K90（annibale）OSS 内核复核记录

本次编译使用 Linux `6.6.144-4k-ga67d0085ef38`。澎湃 4 原厂参照为 `OS4.0.6.0.XPKCNXM`。AOSP 参照取自 annibale 设备仓库锁定的模块和正常启动加载表，该提交使用 `OS3.0.8.0.WPKMIXM` 预编译内核。本次源码构建仍需在两套 ROM 上实机验证开机、音频路由、充电和温控。 [AOSP 模块参照](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)

## 源码和编译

| 源码 | 已编译提交 |
| --- | --- |
| 内核 | [a67d0085ef38](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/a67d0085ef38516e8c4c327cbc00bb65483c153d) |
| 模块 | [b13462dbe68e](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/b13462dbe68e53bb245bf320cef7821cc8ea46d4) |
| 设备树 | [6b2477d57a37](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/6b2477d57a37ed07d099e50f9913c47afa39a2c7) |

澎湃 4 清单有 629 个唯一模块名，包含备选硬件。原厂同名源码覆盖从 R54 的 561 增至 R55 的 574，R56 和 R57 为 579。R57 实际编出 484 个内核树模块和 104 个外部模块，其中 9 个名称仅见于本次源码构建。已按完整构建包的 SHA-256 清单逐一核验 636 个文件。构建检查涵盖 ARM64、vermagic、符号 CRC 和硬依赖顺序。 [R55 ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/47061100146) · [R56 ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/47068200414) · [R57 ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/47076204315)

设备树覆盖 8 个基础 DTB、2 种功放和 2 种显示配置。32 个组合均通过 overlay、供电和 SPU 检查。模块仓库的 392 项本地回归测试全部通过，包含真实 `bpfmt`、原厂 EROFS、源码装配生成的 EROFS，以及设备树交接测试。 [R57 设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/47076203787)

## 正常启动装配及文件系统回读

| 功放 | vendor_boot 模块 | system_dlkm 模块 | vendor_dlkm 模块 | 合计 | vendor_dlkm 镜像字节 |
| --- | ---: | ---: | ---: | ---: | ---: |
| TFA | 100 | 1 | 198 | 299 | 26050560 |
| SIA | 100 | 1 | 199 | 300 | 25935872 |

已按两种功放分别核验装配清单，再生成并解开 `system_dlkm` 和 `vendor_dlkm` 共四份 EROFS。文件名、文件内容、属主、权限和 SELinux 标签均通过回读。已在两份 `vendor_dlkm` 中读取到 `mi_thermal_interface` 的三个依赖 `panel_event_notifier`、`mca_smart_charge`、`mca_event`，以及 `nxp_nci` 对 QTEE 接口 `get_client_env_object` 的导入 CRC `0x2b040504`。

两种功放的离线镜像都使用原厂 `boot.img` 与 `vendor_boot.img` 作为头部和分区边界参照。源码装配的 `vendor_boot` v4 含平台 ramdisk 与 DLKM ramdisk 两个非空表项，后者装入 100 个早期模块。AOSP 工具独立解包后，内核、DTB、bootconfig、两个片段和模块内容均与输入一致。以下为离线 `native` 显示配置的结果。

| 功放 | boot 字节 | vendor_boot 字节 | DTBO 字节 | 两个 ramdisk 字节（平台 / DLKM） |
| --- | ---: | ---: | ---: | ---: |
| TFA | 36876288 | 5320704 | 1230989 | 2728 / 2048897 |
| SIA | 36876288 | 5320704 | 1231389 | 2728 / 2048897 |

## 音频

从小米公开的本机代码补入 WCD9378 配套的 SDCA 驱动与四种备选功放。两份装配的 `modules.load` 均先加载 `sdca_registers_dlkm`，再加载 `wcd9378_dlkm`。TFA 装配只选择板上 TFA 功放，SIA 装配选择相应的 SIA 功放与调谐模块。另四种备选功放参与源码编译。 [MiCode 本机音频源码](https://github.com/MiCode/vendor_qcom_opensource_audio-kernel/tree/9147f89e4e5814fe172f0f5cd3b774642c27c282)

| 模块 | 两套参考模块共有的导出符号数 | 源码 ELF 同名且 CRC 一致 |
| --- | ---: | ---: |
| `sdca_registers_dlkm` | 2 | 2 |
| `wcd9378_dlkm` | 14 | 14 |
| `cs35l43_dlkm` | 32 | 32 |
| `tas25xx_dlkm` | 8 | 8 |
| `aw882xx_dlkm` | 0 | 0 |
| `fs19xx_dlkm` | 1 | 1 |

`aw882xx_dlkm` 没有对外导出符号，已检查其实际 ARM64 模块和依赖。R56 首次比对 WCD9378 时，有六个耳机检测接口的 CRC 与两套参考模块不同。R57 对齐了本机 MBHC 结构、插入及按钮消抖、麦克风偏置处理和 `USB Headset Direction` 混音控件。两份装配内 `machine_dlkm` 的 `wcd9378_mbhc_hs_detect` 导入值均为 `0x7fcc9736`，与配套 WCD9378 和两套参考模块一致。该控件在成功切换后更新，下一次插入检测会清零。模拟 USB 耳机支持开关沿用本机设备树的 `<0>`，实际 USB 音频仍需分有源数字转接器和无源模拟转接器验证。

已分别对原厂的 8 个最终设备树和源码的 32 个最终设备树解码声卡属性。40 个组合的 `qcom,msm-mbhc-usbc-audio-supported` 都为 `<0>`。原厂另有可选的 `qcom,uart-audio-sw-gpio` 调试引脚引用。32 个源码组合中没有这项可选接线，当前关闭的模拟检测分支也不使用它。

## 仍缺的 50 个同名模块

下表用正常启动 `modules.load` 中从 1 开始的行号定位每个条目。已逐个复核四份加载表的文件哈希与行号，以及 50 个澎湃 4 模块的文件哈希。澎湃 4 的 `vendor_boot` 和 `vendor_dlkm` 各有 25 项。其中 15 和 19 项也在 AOSP 参照对应分区的加载表中。AOSP 列的空项只表示该参照的正常加载表没有请求该名称。

对两份系统清单都请求的 34 项，还逐一比对了 `.text`、`.rodata`、`.data`、`__versions` 的存在性和内容。15 项所比段相同，19 项至少有一段不同。这个字段用于安排后续移植和 ABI 对照。每项的硬件必要性、功能和装机状态仍需逐项验证。 [原厂基线清单](annibale-r54-gap-inventory.json)

### `vendor_boot`

| 模块 | 澎湃 4 行号 | AOSP 行号 | 所比 ELF 段 |
| --- | ---: | ---: | --- |
| `plat_common` | 2 | — | — |
| `perf_actuator` | 3 | — | — |
| `rtg` | 4 | — | — |
| `vip_sched` | 5 | — | — |
| `xr_qi` | 6 | — | — |
| `xr_qs` | 7 | — | — |
| `mi_game` | 8 | — | — |
| `dynamic_readahead` | 13 | — | — |
| `cpq` | 14 | 6 | 有差异 |
| `mi_power` | 85 | 77 | 有差异 |
| `perf_helper` | 86 | 78 | 有差异 |
| `xm_power` | 96 | 88 | 相同 |
| `mi_memory` | 129 | 121 | 有差异 |
| `mi_wq_dynamic_priority` | 135 | — | — |
| `io_monitor` | 136 | 127 | 有差异 |
| `node_cache` | 137 | — | — |
| `binder_gki` | 138 | 128 | 有差异 |
| `millet_core` | 139 | 129 | 有差异 |
| `millet_pkg` | 140 | 130 | 有差异 |
| `millet_hs` | 141 | 131 | 相同 |
| `millet_binder` | 142 | 132 | 相同 |
| `millet_sig` | 143 | 133 | 相同 |
| `millet_oem_cgroup` | 144 | 134 | 相同 |
| `mist` | 145 | 138 | 相同 |
| `debug_ext` | 149 | 142 | 有差异 |

### `vendor_dlkm`

| 模块 | 澎湃 4 行号 | AOSP 行号 | 所比 ELF 段 |
| --- | ---: | ---: | --- |
| `lb` | 2 | 2 | 有差异 |
| `sc8581_sy6541` | 158 | 158 | 有差异 |
| `mca_pwm_fan` | 168 | — | — |
| `unfairmem` | 194 | 193 | 相同 |
| `mi_mempool` | 195 | 194 | 有差异 |
| `mi_reclaim` | 196 | — | — |
| `scene_swappiness` | 197 | 197 | 有差异 |
| `rsmc_driver` | 220 | 220 | 有差异 |
| `ufs_ffu` | 221 | 221 | 有差异 |
| `hangdetect` | 223 | 223 | 相同 |
| `dump_binder` | 229 | — | — |
| `rss_monitor` | 230 | — | — |
| `perfmgr` | 231 | 229 | 相同 |
| `unionpower` | 232 | 231 | 相同 |
| `powersave` | 233 | 232 | 相同 |
| `minet` | 274 | 274 | 相同 |
| `miicmpfilter` | 275 | 275 | 相同 |
| `mibbr` | 276 | 276 | 有差异 |
| `miscore` | 277 | — | — |
| `matt` | 278 | 278 | 有差异 |
| `mitee_dlkm` | 380, 526 | 380, 525 | 有差异 |
| `tango32` | 394 | — | — |
| `stm_st54se_gpio` | 523 | 522 | 有差异 |
| `stm_nfc_i2c` | 531 | 530 | 相同 |
| `process_monitor` | 533 | 532 | 相同 |

## 后续优先核对的依赖

原厂模块的 `.modinfo` 显示 `msm_drm`、`msm_kgsl` 和 `sched_walt` 依赖 `xr_qi`，`xr_qi` 又依赖 `perf_actuator`、`plat_common` 和 `vip_sched`。Binder 路径上 `binder_gki` 与 `millet_pkg` 都依赖 `millet_core`。这些是原厂的硬依赖记录。源码版本自己的依赖已经过同一轮构建的符号与装配校验，调度策略、GPU 性能与进程管控行为仍待对照。

单独从两套参考 `.ko` 的导出表读取 `millet_core`。澎湃 4 有 23 个导出，AOSP 参照有 13 个，12 个同名导出的 CRC 一致。澎湃 4 特有的 11 个导出分属 `core_uid_hash_*` 和 `uid_rec_hash_*`，AOSP 参照另有 `core_uid_rec`。小米公开的 `dijun-v-oss` 代码可作 Millet 消息及 hook 注册的参照，其中 `millet_core.c` 有 9 项显式导出，仍需补齐本机的 UID 接口。 [MiCode Millet 源码](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xring-modules/drivers/mihw/millet/millet_core.c)

主充电泵在 8 个原厂组合中均使用 `sc8585_master@6e`。该节点和 I²C 地址由多个芯片共用。当前 `sc8581` 源码会读取芯片 ID，识别 SY6541 时返回 `-ENODEV`。原设备树三档 USB 过压保护值为 21000、14000、6500 mV。公开 SY6541 参考寄存器从 11000 mV 起按 1000 mV 编码，另有 7500 mV 专用编码，无法用这张表表示 6500 mV。这台设备的芯片型号和 SY6541 对应的保护方案仍待确认。 [本机设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/blob/6b2477d57a37ed07d099e50f9913c47afa39a2c7/qcom/annibale-charger-common.dtsi#L71) · [SY6541 寄存器定义](https://github.com/Content-Creation-Club/android_kernel_device_modules_xiaomi_dash/blob/722ad0c6e612bbea06c0a58a6a5b2d0519d6cd67/drivers/power/supply/sy6541_reg.h#L210)
