# Redmi K90 标准版（annibale / SM8750）R63 验证记录

内核版本为 `6.6.144-4k-g645e88314ab7`。澎湃基线为 `OS4.0.6.0.XPKCNXM`，AOSP 参照取自 [annibale 设备项目的模块和正常启动加载表](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)。该项目使用 `OS3.0.8.0.WPKMIXM` 预编译内核。本次核验范围为源码编译、设备树、模块装配和镜像回读。R63 未在两套 ROM 上启动，不能作为刷机包使用。

## 源码和编译记录

三个仓库均使用 K90 的 `annibale` 分支。构建由模块仓库的 `annibale-oss-build` 分支触发，两个配套仓库的提交锁定在 [构建配置](../../configs/annibale-ci-pins.json) 中。

| 项目 | 锁定版本 |
| --- | --- |
| 内核 | [645e88314ab7](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/645e88314ab7117a9cc2f0ddbff68a550a4adb03) |
| 模块和装配规则 | [9104346fff77](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/9104346fff7771c06b26149194fd9d7184fdfad3) |
| 设备树 | [960d27e3a2ce](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/960d27e3a2ce3d9463291b91cfb36f16e6b22b33) |
| GitHub Actions | [ARM64 构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51713240067) · [DTB 与 DTBO](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51713240049) |

## R63 温控修复

R62 的供电和传感器引用检查没有覆盖所有温区的触发点和冷却映射。逐一解析 8 个原厂组合后，发现下列偏差。R63 只在 Annibale 专用设备树中修正，保留通用 SUN、SUNP 的配置。

| 范围 | R62 | R63 对应原厂值 |
| --- | --- | --- |
| 9 个 CPU 温区的首级冷却 | 暂停单核，被动轮询间隔为 0 | 按 CPU0 或 CPU6 所在集群调频，被动轮询间隔为 4 ms |
| TP 板型上述 9 个 CPU 温区的首级应急触发点 | 118 °C | 95 °C |
| TP 板型 8 个 GPU 温区的 tj_cfg | 105 °C | 95 °C |
| 非 TP 板型相应 CPU 和 GPU 触发点 | 108 °C 和 95 °C | 保持 108 °C 和 95 °C |
| socd | 多一条耗电值 90 的触发点及 CPU、GPU、CDSP 三个限制 | 保留 HAL 和 thermal-engine 两个值为 100 的监测点，无额外冷却映射 |

`socd` 上报的是 100 减电池剩余百分比。R63 的 `bcl_soc` 在 MCA 电池驱动之后加载，按实例处理电量事件，每次获取电池引用后都释放。读取失败或越界时跳过本次事件，避免误报满电或重复报告上一次越过阈值的事件。移除时先注销通知，再取消工作并关闭温区。测试覆盖原厂双监测点、0% 充回 1%、有回差和无回差的双向变化、电池替换、注册失败以及工作执行期间卸载。

将 8 个基础 DTB 分别与 2 种功放、2 种显示配置合并，共 32 个最终组合。对每一组解析传感器和冷却设备的实际引用并比对顺序、启用状态、轮询、触发点和回差。每组的 92 个温区、290 个触发点和 93 个冷却映射都与对应原厂组合一致，其中启用 87 个温区、275 个触发点及 92 个冷却映射。原始 8 个板型单独合并的结果也相符。回归检查拒绝了全部 32 个旧版组合和修正后注入的 448 个温控反例。

## 同轮合入的其他修复

- R58 的 `millet_oem_cgroup` 引用了未导出的 `cgroup_mutex`。内核现在封装 freezer 附加检查的注册、注销和锁操作，锁保持私有。该模块继续仅编译。KGSL 在初始化失败和解绑时清理定时器、触摸回调及 devfreq 工作。
- 重新划分可信虚拟机、OEMVM 和 MiTEE 共享区，停用重叠的旧 OEM 预留区。每个最终组合的 47 段有效固定预留内存与原厂相符，均无重叠。只保留一个 4 MiB 的 ramoops 后端。可信虚拟机保留 3 个 virtio 后端，OEMVM 的 virtio 后端数为 0，设备树为 MiTEE 指定独立共享区。
- 32 个最终组合均启用 FastRPC、IPCLite、MMRM 和 FSA4480。IPA、SMEM mailbox 和 QBT 只用于 4 个 SUN 板型，硬件围栏只用于 4 个非 TP 板型。硬件围栏和 SYNX 必须来自同一批编译。
- 装入 `smp2p`、`qrtr_smd`、`reboot_mode`、`qcom_pon`、`cdsprm`、`ir_spi`、`xiaomi_wifi_gpio` 和 `qti_userspace_cdev`。检查 PON 父设备先于按键驱动、SMP2P 先于远程处理器和邮箱、GLINK 先于 IPCRTR。
- QMI 服务重置期间，旧套接字回调可能与句柄释放并发。现已修复这一竞争，并按温控实例记录初始化进度和退出时序。装入 `qti_qmi_sensor_v2` 和 `qti_qmi_cdev`，二者都在 `qrtr_smd` 和 `qmi_helpers` 之后加载。核对 7 个基带温区索引、22 个基带和 4 个 CDSP 冷却客户端。

## 编译和离线装配

本地 Clang 19 和 GitHub Actions 的 Android clang-r510928 均编出内核、484 个内核树内模块和 128 个外部模块。两边各自通过严格 modpost、ARM64、vermagic 和导入 CRC 检查。按模块累加，有版本信息的导入记录分别为 32,449 条和 32,452 条。两套工具链下有 8 个模块的导入条数不同，均在各自的构建中解析成功。两边的 612 个模块名、硬依赖和软依赖集合一致。内核与模块应使用同一批产物。R61 至 R63 本地内核的 19,627 个导出符号、提供方和 CRC 不变。外部模块的 2,502 个导出在 R62 和 R63 之间也没有变化。

云端两套通用装配的模块名和目标路径与本地一致。设备树的 1 个 DTB 容器和 4 个 DTBO 容器逐字节一致，32 个合并结果的 SHA-256 一致。另下载并回读了云端 ARM64 归档，逐项核对清单所列的 660 个文件及两份通用装配中的模块。使用下载的容器重新叠加后，32 份设备树与本地合并结果逐字节相同。

云端 ARM64 内层构建归档的 SHA-256 为 `100ddce7157d8bae900ff4e1d02d0c449e2e806c9f9cb3cf30966fa9d8c0090a`。

| 正常启动方案 | vendor_boot | system_dlkm | vendor_dlkm | 合计 |
| --- | ---: | ---: | ---: | ---: |
| 通用 · TFA | 107 | 1 | 219 | 327 |
| 通用 · SIA | 107 | 1 | 220 | 328 |
| 澎湃增强 · TFA | 108 | 1 | 220 | 329 |
| 澎湃增强 · SIA | 108 | 1 | 221 | 330 |

本地按通用和澎湃增强两种配置，各自搭配 TFA 或 SIA、默认或原生显示，共 8 套离线镜像。装配复用原厂启动镜像布局和必要元数据，逐项回读 boot、双片段 vendor_boot、DTBO 和两份 EROFS，并核对两份文件系统的内容、权限及 SELinux 标签。同一组只切换显示模式时，只有 DTBO 发生变化。澎湃增强配置额外加入早期 `dynamic_readahead` 和后期 `miscore`，启用 `scene_swappiness os4_foreground=1`。通用配置不写入此参数。

按三个分区的加载顺序检查，每套配置的 788 条硬依赖和 30 条软依赖顺序均满足。首阶段有一处时序差异需要实测。两份参照的早期 ramdisk 中都包含 `msm_performance`，正常启动表在后期显式加载它。R63 只在 `vendor_dlkm` 安装，所以 `sched_penalty` 在首阶段请求的这条后置软依赖要等到后期才可用。

本地回归包含内核 58 项、模块与装配 429 项、设备树 21 项。内核测试用 GCC 和 Clang 各跑一次，计数不叠加。本地 AddressSanitizer 测试关闭了泄漏检测。另测 224 个板级反例和 96 个 QMI 反例，均被拒绝。

FastRPC 的 `reg` 为 4 字节，父节点使用默认地址和长度单元，仍有 DTC 格式警告。驱动按单个 u32 读取，已核对每个组合的 18 个上下文和 60 个 IOMMU 映射。另有内核 Makefile 重复 DT 目标定义和外置模块 QSEECom 头文件弃用警告。

## 两套 ROM 的同名模块覆盖

| 参照口径 | 已编译同名模块 | 缺少 |
| --- | ---: | ---: |
| 澎湃 4 全清单，含 system_dlkm | 602 / 629 | 27 |
| 澎湃 4 正常启动的两个 vendor 分区 | 508 / 535 | 27 |
| AOSP 参照正常启动的两个 vendor 分区 | 505 / 527 | 22 |
| 两套 vendor 清单去重 | 509 / 543 | 34 |

相较 [R57](annibale-r57-qualification.md)，澎湃 4 全清单的同名覆盖从 579 增到 602。R63 新装入的 `bcl_soc` 之前已编出，所以同名覆盖与 R62 相同。名称匹配无法证明硬件可用，部分驱动仅编译，加载表中也包含备选硬件。

两套清单共有 15 项缺口，澎湃 4 独有 12 项，AOSP 参照独有 7 项。下表按这三组排列。B 表示 `vendor_boot`，D 表示 `vendor_dlkm`。数字为参照 `modules.load` 中的行号。最后两列为参照模块导入中，本地 R63 导出提供方具有相同符号名和 CRC 的条数与导入总数。即使全部匹配，仍需单独审核驱动来源、装配和运行情况。未混装参照二进制。

| 缺少的同名模块 | 澎湃 4 位置 | AOSP 参照位置 | 澎湃 4 导入匹配 | AOSP 导入匹配 |
| --- | --- | --- | ---: | ---: |
| `cpq` | B 14 | B 6 | 57 / 58 | 52 / 52 |
| `debug_ext` | B 149 | B 142 | 51 / 52 | 52 / 52 |
| `io_monitor` | B 136 | B 127 | 64 / 64 | 64 / 64 |
| `lb` | D 2 | D 2 | 124 / 124 | 117 / 117 |
| `matt` | D 278 | D 278 | 150 / 150 | 128 / 128 |
| `mi_memory` | B 129 | B 121 | 52 / 55 | 52 / 55 |
| `mi_power` | B 85 | B 77 | 54 / 57 | 54 / 57 |
| `mist` | B 145 | B 138 | 49 / 51 | 49 / 51 |
| `mitee_dlkm` | D 380, 526 | D 380, 525 | 187 / 187 | 187 / 187 |
| `perf_helper` | B 86 | B 78 | 76 / 77 | 76 / 77 |
| `rsmc_driver` | D 220 | D 220 | 80 / 80 | 77 / 77 |
| `sc8581_sy6541` | D 158 | D 158 | 36 / 44 | 36 / 44 |
| `stm_nfc_i2c` | D 531 | D 530 | 58 / 58 | 58 / 58 |
| `stm_st54se_gpio` | D 523 | D 522 | 25 / 25 | 22 / 22 |
| `ufs_ffu` | D 221 | D 221 | 30 / 32 | 30 / 32 |
| `dump_binder` | D 229 | — | 38 / 38 | — |
| `mi_game` | B 8 | — | 171 / 194 | — |
| `mi_reclaim` | D 196 | — | 53 / 55 | — |
| `mi_wq_dynamic_priority` | B 135 | — | 38 / 39 | — |
| `node_cache` | B 137 | — | 71 / 71 | — |
| `perf_actuator` | B 3 | — | 8 / 8 | — |
| `plat_common` | B 2 | — | 11 / 11 | — |
| `rtg` | B 4 | — | 16 / 20 | — |
| `tango32` | D 394 | — | 31 / 31 | — |
| `vip_sched` | B 5 | — | 56 / 65 | — |
| `xr_qi` | B 6 | — | 109 / 113 | — |
| `xr_qs` | B 7 | — | 43 / 56 | — |
| `binder_prio` | — | D 196 | — | 14 / 14 |
| `ftun` | — | D 277 | — | 127 / 127 |
| `metis` | — | B 137 | — | 209 / 219 |
| `mi_schedule` | — | B 136 | — | 67 / 67 |
| `migt` | — | D 230 | — | 136 / 221 |
| `miloadtrace` | — | B 135 | — | 77 / 122 |
| `miwill` | — | D 273 | — | 98 / 98 |

## 实机验证前的限制

- 原厂 8 个组合和源码 32 个组合都使用 `sc8585_master@6e`。已选择带芯片 ID 校验的 `sc8581`，尚无实机证据确认主充电泵型号。保留原厂 6500 mV 档位，识别为 SY6541 时继续返回 `-ENODEV`，未用近似保护值强行绑定。
- [MiTEE 公开候选](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/mitee_dlkm) 仅隔离编译。两份参照各有 187 个导入和 3 个导出通过 CRC 比对，候选额外引用 `__sw_hweight32`。候选未装入，仍需核对固件、可信应用和安全界面。NFC 节点为 `qcom,sn-nci`，本轮选择 `nxp_nci`，未启用 ST 备选驱动。
- 尚未实测各驱动探测、HAL、标定、按键、IR、Wi-Fi SAR、相机和音频路由、温控读数与降频回落、子系统重启后的恢复及待机功耗。镜像没有新增 AVB 签名。原厂二进制和个人日志均未随源码发布。
