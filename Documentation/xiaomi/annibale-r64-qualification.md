# Redmi K90 标准版 R64 验证记录

机型为 annibale，平台 SM8750，内核 `6.6.144-4k-g080de39f8002`。基线和 [R63](annibale-r63-qualification.md) 相同。澎湃 4 使用 OS4.0.6.0.XPKCNXM 的正常加载表，AOSP 使用 [annibale 设备项目](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules) 的正常加载表和模块作参照。后者基于 OS3.0.8.0.WPKMIXM，不能代表所有 AOSP ROM。

本轮新增五个同名源码模块，两个进入正常装配，三个只编译。另有三个已编译模块在临时目录独立试装。尚未完成全量替代、真机启动、HAL 和功耗验证。所有镜像仅供离线检查。

## 可复核的版本

| 仓库 | 构建使用的提交 |
| --- | --- |
| 内核 | [080de39f8002](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/080de39f8002cbdacb4f48aa9e948af08bf4523a) · [休眠统计和 CPQ](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/b856f808826ac13ff52588b626e981f7f90326cc) |
| 模块 | [f5f005715a47](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/f5f005715a4773f127619edc9a0757bf0800fe70) · [新增驱动和加载约束](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/e6f7dbe2dd7e819e8e1a4feb45a66fc6d1912575) |
| 设备树 | [3884e12050fd](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/3884e12050fdb5b574ec72943ebb9fd95029ed81) |

三个源码仓库使用 `annibale`，构建从模块仓库的 `annibale-oss-build` 触发。[第一次云端前置测试](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51725545036) 发现 I/O 测试用 8 字节数组模拟内核的整页缓冲区。改为 PAGE_SIZE 后，在 GCC 和 Clang 开启强化检查的条件下都通过了 24 项前置测试。该修正保留了严格告警。

本地 ARM64 模块编译开始时的模块提交为 `e6f7dbe2dd7e`。后续编译提交只修改宿主测试和设备树版本锁定，设备树提交只修改校验器和测试。下文的装配对账和监测器试装工具为编译完成后的独立检查，无需安装在手机上。

## 正常加载表的两处增加

- [mi_memory](../../xiaomi/memory/annibale/mi_memory.md) 在 `ufs_qcom` 之后加载。初始化只注册节点，按需读取标准描述符。缺少引导程序提供的 DDR 信息时，单项属性返回错误，`/proc/mv` 仍可报告 UFS 行。存储恢复后会再次核对逻辑单元和控制器状态。未引入私有命令、设备序列号读取或固件更新。UFS 查询有可能唤醒存储设备。
- [mi_power](../../xiaomi/power/annibale/mi_power.md) 在 `qcom_stats` 之后加载。前者提供 8 个类属性和 10 个只读休眠节点，按需汇总可用记录。后者按子系统名称解析统计，避免 SLPI、GPU、显示等项目错位。修正 CX 投票的 28 项和 29 项缓冲区处理、LLC 首次读取、DDR 短记录和休眠诊断输出。原有 11 个导出与两套参照 CRC 均一致，新增 `qcom_stats_read_sleep` 供同批模块使用。
- `mi_power` 的 13 个原厂导出中仅提供 `mi_power_mode`，两套参照 CRC 均为 `0x015aded3`。未实现原厂 PMIC 回调、调试寄存器操作及私有指针传递。原厂模块与源码模块混装的接口要求仍未满足。

原厂 8 份及源码 32 份合并设备树都使用主 UFS 控制器、v4 RPMh 统计区及 AOSS QMP 通道。校验器会拒绝主控制器被标成次级、统计窗口缩短、QMP 引用错误和父设备停用等配置。

## 仅编译的新增模块

| 模块 | 可验证范围 | 仍未覆盖 |
| --- | --- | --- |
| [cpq](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/blob/080de39f8002cbdacb4f48aa9e948af08bf4523a/block/cpq.c) | 常规 UFS 调度，AOSP 参照的 12 个属性名和初始化参数 | 澎湃 XR QoS 分级、Zoned 块设备、多队列并发与真机性能 |
| [io_monitor](../../xiaomi/monitor/annibale/io_monitor/README.md) | 5 个布尔参数、14 个跟踪点的 CRC、聚合计数和失败回滚 | 原厂事件格式、异步推送和按进程记录 |
| [dump_binder](../../xiaomi/millet/annibale/dump_binder.md) | 澎湃独有，默认关闭，按需统计系统进程的异步缓冲区压力 | 原厂读取协议和跨内核 Binder 布局兼容性 |

这三项在两种正常方案中均被禁止加载。CPQ 也没有改变当前默认 I/O 调度器。

## 云端构建和归档回读

[ARM64 构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51725973560) 和 [设备树构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51725973551) 均通过。下载的五个 Actions 归档逐一通过 GitHub SHA-256 校验。内层 ARM64 压缩包的 SHA-256 为 `fde83c57ae0f90f52ecb137ffe90eca25416e34463655176ea5a255956d253dd`。复核了清单中的 665 个文件哈希、ARM64 Image、所有 617 个模块及 32,648 条带版本的导入。云端两套通用装配的实物也通过[装配核验工具](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/ca01ebcced2282b3773aad7e6bc23dd4c0106205)检查。由云端 1 个 DTB 容器和 4 个 DTBO 容器重新合成的 32 个结果逐字节等于本地结果。

**本地与云端的模块不能混装。** 本地使用 Debian Clang 19.1.7，云端使用锁定的 Android Clang 18.0.0。两边的模块名称、硬软依赖、别名、许可和固件声明集合一致。8 个模块的外部函数导入集合有差异，云端多 6 个导入、本地多 3 个。本轮新增的 5 个模块没有这类差异。

两边的 22,131 个导出名称相同，其中 131 个 CRC 有差异，涉及 cfg80211 的 116 项、mac80211 的 1 项及内核内建的 14 项，影响 28 个模块。对照两份配置发现本地支持 `CONFIG_CC_HAS_COUNTED_BY`。用本地 Kbuild 的预处理参数重放版本生成，先重现这 131 个本地值，再仅在内存中的预处理副本去掉 `__counted_by__` 属性，全部重现云端值。实验没有改动代码、符号表、模块或校验规则。版本字符串相同仍需使用同一批次的内核与模块。

## 编译与装配的差别

本地用 Clang 19 编译内核和 485 个树内模块、132 个外部模块，严格 MODPOST 通过。617 个模块共核对 32,645 条版本化导入。R63 的 19,627 个内核导出及 2,502 个外部导出均保留原提供方、命名空间、导出类型和 CRC。新增两个导出为 `qcom_stats_read_sleep` 和 `mi_power_mode`。

| 同名源码覆盖 | R63 | R64 | 仍缺 |
| --- | ---: | ---: | ---: |
| 澎湃 4 参考全集，含 system_dlkm | 602 / 629 | 607 / 629 | 22 |
| 澎湃 4 正常 vendor 启动清单 | 508 / 535 | 513 / 535 | 22 |
| AOSP 参考正常 vendor 启动清单 | 505 / 527 | 509 / 527 | 18 |
| 两套正常 vendor 清单并集 | 509 / 543 | 514 / 543 | 29 |

下面按实际 `modules.load`、每个已装文件和分区位置重新统计。通用方案对照 AOSP，增强方案对照澎湃 4。每行的同名装入数包括跨分区放置的 13 个模块。已编译未装入列也包括其他板型的时钟、功放和可选调试驱动，不能据此断言对应数量的硬件不可用。

| 方案 | vendor_boot | system_dlkm | vendor_dlkm | 总数 | 参照同名装入 | 已编译未装入 | 无同名源码产物 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 通用 TFA | 109 | 1 | 219 | 329 | 326 | 183 | 18 |
| 通用 SIA | 109 | 1 | 220 | 330 | 327 | 182 | 18 |
| 澎湃增强 TFA | 110 | 1 | 220 | 331 | 328 | 185 | 22 |
| 澎湃增强 SIA | 110 | 1 | 221 | 332 | 329 | 184 | 22 |

装配总数还包括 system_dlkm 的 `rfkill`、源码提供方 `qcom_pdr_msg` 和异名候选 `sc8581`。相对原厂加载分区，4 个摄像及视频时钟后移，9 个供电、温控和 TME 相关模块前移。这些位置沿用 R63。增强方案额外选择 `dynamic_readahead` 和 `miscore` 并设置前台交换策略。各方案的 789 条硬依赖、30 条软依赖和 23 条板级供应顺序检查通过。与 R63 相比，唯一增量为 vendor_boot 两项。

两种功放、两种 ROM 方案分别试装默认和原生显示配置，共 8 套。回读 boot、v4 双片段 vendor_boot、DTBO 和两份 EROFS DLKM。两种显示配置之间仅 DTBO 有变化。镜像使用原厂打包布局和必要的元数据，未新增 AVB 签名。原厂镜像、原始模块、设备日志和个人数据均未随源码发布。

## 临时装配与反例

在一次性目录内，按上表顺序对四个正常方案各追加 `qcom_cpuss_sleep_stats_v4`、`memlat`、`bwmon` 到 vendor_dlkm，依次得到 332、333、334、335 个模块。删除这三项后，原有加载顺序与正常方案相同。临时装配在校验结束后销毁，不影响上表。

- CPUSS v4 的六个计数器名称与偏移、寄存器窗口和唯一启用实例均匹配。未同时选择旧版 CPUSS。
- 内存监测覆盖 DDR、LLCC、DDRQoS 三组共 10 个监测器和两个带宽监测器。核对每核 PMU 事件、频率映射、共享 IRQ 和带宽投票目标。32 组每组注入 13 个反例，416 个全部被拒绝。原厂两项分别有 11 个和 5 个 `mist` 导入。源码使用高通 DCVS 与 PMU 接口，未恢复小米专用调度行为。驱动将注册中断、调度回调或定时器，尚无实机性能与功耗结果。
- 本地回归包含内核 61 项、模块及装配工具 440 项、设备树 24 项。内核用 GCC 和 Clang 各跑一次，计数不重复。容器中 AddressSanitizer 运行时关闭了 LeakSanitizer。资源释放、通知注销、失败回滚和在途访问另有断言。

### 复核命令

模块仓库根目录执行。变量指向同次编译使用的内核输出目录、外部模块输出目录、设备树源码根目录、32 份合并树所在目录、已生成的正常装配目录和两项宿主工具。对澎湃增强装配，在第一条命令后追加 `--os4-services`。

```bash
python3 -B tools/audit_annibale_oss_stage.py \
  --stage "$STAGE" --verification "$EXT/verification.json" \
  --modules-builtin "$KOUT/modules.builtin"
python3 -B tools/qualify_annibale_monitors.py \
  --kernel-out "$KOUT" --module-stage "$EXT" --devicetrees "$DT_SRC" \
  --dt-images "$DT_OUT" --depmod "$DEPMOD" --strip "$STRIP"
```

## 剩余同名缺口

- 两套共有 11 项，包括 `debug_ext`、`lb`、`matt`、`mist`、`mitee_dlkm`、`perf_helper`、`rsmc_driver`、`sc8581_sy6541`、`stm_nfc_i2c`、`stm_st54se_gpio`、`ufs_ffu`。
- 澎湃 4 独有 11 项，包括 `mi_game`、`mi_reclaim`、`mi_wq_dynamic_priority`、`node_cache`、`perf_actuator`、`plat_common`、`rtg`、`tango32`、`vip_sched`、`xr_qi`、`xr_qs`。
- AOSP 参照独有 7 项，包括 `binder_prio`、`ftun`、`metis`、`mi_schedule`、`migt`、`miloadtrace`、`miwill`。

两份正常加载表列出两只 STM 备选 NFC 驱动，但 8 份原厂合并树和 32 份源码合并树均只有启用的 NXP 节点，未发现 STM 节点或对两只 STM 驱动的硬依赖、软依赖。也未找到 `xiaomi_rsmc` 对应的设备树绑定。这三项仍保留在同名缺口中。

主充电泵仍缺实机芯片 ID。沿用 R63 的探测保护，SY6541 不匹配时返回 `-ENODEV`，不改保护阈值。MiTEE 在隔离编译中对两套参照各匹配 187 个导入和 3 个导出，仍需验证固件、可信应用和安全界面。UFS 固件更新、XR QoS 和 AOSP 专用调度组件仍未完成。没有刷写分区，也没有对真机充电、休眠、温控、相机或通话作通过判定。
