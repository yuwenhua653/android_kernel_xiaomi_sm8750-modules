# Redmi K90 标准版 R65 至 R68 适配与核验

适用机型为 annibale（SM8750），内核为 `6.6.144-4k-gc3454edb95bd`。以 [R64](annibale-r64-qualification.md) 为起点，本轮新增 28 个仅编译的候选模块，并将另外 18 个已编译模块加入四套常规离线装配方案。所有试装结果均未通过真机验证，禁止直接刷入。

## 版本与复核入口

三仓源码使用 `annibale`，Actions 从模块仓库的 `annibale-oss-build` 触发。R68 使用[内核 c3454edb95bd](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/c3454edb95bd1714ec903c79de442af08624dee5) 和[设备树 d1f0ef4d8a4c](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c)。[版本锁定文件](../../configs/annibale-ci-pins.json) 包括两仓提交及 Android 工具链版本。

| 轮次 | 模块提交 | ARM64 构建 | 设备树构建 |
| --- | --- | --- | --- |
| R65 | [7cd7021666d0](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/7cd7021666d03e40d37e06fa83b131c4bb5165df) | [51733810714](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51733810714) | [51733810717](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51733810717) |
| R66 | [b7276f020bd7](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/b7276f020bd75affea2ebda1b54a51acc68c3a81) | [51735735084](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51735735084) | [51735735077](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51735735077) |
| R67 | [34029e0f5bc5](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/34029e0f5bc5421a918a3e759be88a48c7873ca9) | [51737084298](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51737084298) | [51737084235](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51737084235) |
| R68 | [1ec2dae4c36d](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/1ec2dae4c36da2aab8000b3233d84b60cd0a7df0) | [51738378799](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51738378799) | [51738378734](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51738378734) |

澎湃 4 使用 OS4.0.6.0.XPKCNXM 的正常加载清单。AOSP 对照为 [annibale 社区设备项目](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)，它使用 OS3.0.8.0.WPKMIXM 来源的模块。这份对照只能说明该清单的覆盖情况。其他 ROM 的 init、HAL、分区布局和 SELinux 仍需按版本核验。

## 本轮进入常规方案的 18 个模块

| 轮次 | 增加的加载项 | 核对内容 |
| --- | --- | --- |
| R65 | `qcom_cpuss_sleep_stats_v4`、`memlat`、`bwmon` | CPU 休眠统计、内存延迟和带宽监测 |
| R66 | `xhci_sideband`、`snd_usb_audio_qmi`、`hdmi_dlkm`、`qti_glink_adc`、`hwmon`、`qti_amoled_ecm`、`leds_qcom_lpg`、`qcom_rng`、`smp2p_sleepstate`、`qsee_ipc_irq_bridge` | USB 音频回调先于 DWC3，检查探测失败和中断回滚，详见[内核变更](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/1815a4c9d62a5564081af0167c1f52fc0aa4dc19) |
| R67 | `qcom_reboot_reason`、`pmic_pon_log`、`qrtr_mhi`、`msm_show_resume_irq` | 两个 PMIC 模块进入早期加载，补齐 MHI 的 IPCR 通道和唤醒中断诊断 |
| R68 | `qti_fixed_regulator` | 按 QTI 专用绑定装配 AVDD 代理，保留内建标准 fixed regulator |

R67 核对了 `mhi → qrtr_mhi → cnss2 → qca_cld3_kiwi_v2` 顺序。修复 QRTR 发送等待、端点移除和失败回收，PMIC 日志处理增加读取范围、短读和失败路径检查。唤醒中断记录增加单实例和注销检查。无线固件启动、实际联网、重启原因回读和休眠唤醒仍待实测。

R68 对照 8 份原厂合并树，发现 5.5 V AVDD 代理继承了 MTP 的 PM8550 GPIO 11。现删除该绑定，保留 1.1 V VDDD 的 GPIO 120。逐节点比较两版最终设备树，仅 AVDD 的 `gpio` 属性被移除。新装配工具会拒绝仍有该引脚的旧覆盖层。

## 覆盖率的含义

| 核对范围 | R64 同名源码 | R68 同名源码 |
| --- | ---: | ---: |
| 澎湃 4 全集，含 system_dlkm | 607 / 629 | 628 / 629 |
| 澎湃 4 正常 vendor 清单 | 513 / 535 | 534 / 535 |
| AOSP 参考正常 vendor 清单 | 509 / 527 | 526 / 527 |
| 两套正常 vendor 清单并集 | 514 / 543 | 542 / 543 |

同名源码计入可编译候选项，不保证已装配、私有接口兼容或功能等价。常规方案只装入经过相应检查的模块。某些设备变体的候选驱动应互斥，不能把两份原厂清单直接合并后全部加载。

## 实际装配与参考差额

四种组合各验证 default、native 两种显示模式。分区计数按照 vendor_boot、system_dlkm、vendor_dlkm 排列。末两列只按各 ROM 正常 vendor 加载表核对，含跨分区的同名项。

| 方案 | 三分区模块数 | 总数 | 装入同名项 | 编出但未装入的参考项 |
| --- | --- | ---: | ---: | ---: |
| AOSP 参考，TFA | 111 + 1 + 235 | 347 | 344 / 527 | 182 |
| AOSP 参考，SIA | 111 + 1 + 236 | 348 | 345 / 527 | 181 |
| 澎湃 4，TFA | 112 + 1 + 236 | 349 | 346 / 535 | 188 |
| 澎湃 4，SIA | 112 + 1 + 237 | 350 | 347 / 535 | 187 |

- 四套方案中各有 13 个同名项所在分区与各自参考不同。另有 `qcom_pdr_msg`、`rfkill`、`sc8581` 三项在对应正常 vendor 参考集合之外。每套还缺 1 个常规构建同名项 `mitee_dlkm`。
- 相对 R64，每套均保留原有模块及安装位置。18 个新增项与其余装配模块之间未发现完全相同的别名。QTI 版还声明了标准 fixed regulator 的别名，内建驱动和 QTI 版的平台驱动名不同，真机仍需确认探测顺序。
- 每套检查 809 条硬依赖、32 条软依赖约束和 33 组供应方顺序。两套澎湃方案单独装入 `dynamic_readahead`、`miscore`，两套 AOSP 参考方案不加载它们。

## 隔离试验与限制

1. [MiTEE 核验](../../tools/qualify_annibale_mitee.py) 以固定修订的公开源码单独编译。一遍读取两套实际参考 ELF，另一遍用锁定的符号摘要核验。每套均匹配 187 个导入和 3 个导出，本地试验还导入 `__sw_hweight32`。临时模块已经清除。可信应用、安全界面和固件交互尚未验证，常规 ZIP 中只保留核验结果。
2. 28 个候选模块分别见[可选服务](../../xiaomi/optional/annibale/README.md)、[调度](../../xiaomi/scheduling/annibale/README.md)、[澎湃服务](../../xiaomi/os4/annibale/README.md)和[硬件变体](../../xiaomi/variants/annibale/README.md)。本地同批源码的 39 条候选模块间符号引用全部匹配。按两套参考 ELF 的导出名和 CRC 交叉对比，这些候选项只匹配澎湃 4 的 31 / 140、AOSP 参考的 26 / 243，不能替换原厂组件混装。MiWiLL、MIST、MATT 和调度策略仍有私有功能缺口。
3. 主充电泵缺少实机 SC8585 或 SY6541 的识别证据，维持原有探测保护。只读的 `sc8581_sy6541` 候选不绑定硬件，不写保护阈值。UFS FFU 只读设备信息，不更新固件。原厂的完整 PON 日志接口与额外 panic 通知尚未覆盖。
4. [独立试装](../../tools/qualify_annibale_isolated.py) 分组检查 3 个基带共享内存模块与 8 个 MPAM、LLCC 模块。它们不进入常规方案。仍需验证 DMA 和共享内存归还、基带重启恢复、缓存分配和固件回滚。调试与性能模块也继续独立处理。

## 编译、设备树与装配复核

本地 R67 编译后到 R68 只改了模块仓库的工具、测试与版本锁定文件，复用了同一批本地内核和模块，按 R68 重新生成设备树并装配。GitHub 为 R68 完整重编。上表 8 个工作流均成功。

- 本地模块仓库 483 项回归和设备树仓库 26 项测试通过。前置测试另在 GCC、Clang 下各通过 69 项。含宿主 C 测试的 ASan 和 UBSan，未启用泄漏检测。
- 每批含树内 485 和外部 160 个 ARM64 模块。严格 MODPOST 通过。Debian Clang 19.1.7 本地核对 33,465 条版本化导入，Android Clang 18 云端核对 33,468 条。两批的模块名、依赖集合、软依赖集合、固件声明、别名和许可证一致。
- 8 个模块的导入集合存在增减，云端独有 6 条，本地独有 3 条。22,193 个同名导出中 131 个 CRC 不同，涉及 cfg80211 的 116 个、内建的 14 个以及 mac80211 的 1 个，影响 28 个模块。该分布与 [R64 工具链对照](annibale-r64-qualification.md) 一致。内核与模块必须按同一轮、同一工具链配套使用。
- 对 GitHub 的 1 个 DTB 和 4 个 DTBO 容器核对 SHA‑256 与实际字节。重新应用覆盖层，8 种底板 × 2 种功放 × 2 种显示模式的 32 个结果均与本地相同。另检查内存、供电、温控和 SPSS 等绑定。监测器校验拒绝 896 组错误输入，基带与缓存校验拒绝 192 组错误输入。
- 5 个 GitHub 外层压缩包按 Actions 返回的摘要核对。内层 `annibale-oss-ARM64-NOT-FLASHABLE.zip` 的 SHA‑256 为 `bc247126693d32e589d3475bf495e5f7874b24860d999165fc7afb1d22a4f6af`，与编译日志一致。核验清单内 694 个文件，并复查两份通用装配归档中所有模块的版本、依赖与装入顺序。

## 使用云端产物独立复装

从已核验的 ZIP 取出内核、模块和符号表，重定位临时目录后再次验证构建输入、每个模块和依赖图。采用同轮云端设备树容器、同一份本地原厂镜像布局和离线工具，独立装配两种 ROM × 两种功放 × 两种显示模式。8 套均通过装配及回读。云端模块没有与本地编译的内核或模块交叉使用。

四套方案各自的三个分区中，`modules.load` 与本地版本逐字节一致。各分区的 `modules.dep` 逐行核对左侧路径、右侧依赖集合与重复项。每套仅 vendor_dlkm 的 `mca_business_charger_comp` 一行存在右侧顺序差异，`mca_lpd_detect` 与 `mca_connector_antiburn` 交换了位置。两者没有互相依赖，均先于充电组件加载。两批各自检查硬、软依赖顺序均通过。使用云端构建重复监测器和两组隔离试装，核验报告与本地完全一致。

这些结果仅涉及离线镜像、设备树与模块装配。未写入分区，未添加 AVB 签名，未发布刷机包。还需验证实际启动、用户空间服务、通话、Wi‑Fi、相机、显示、充电及待机。不能从同名覆盖率推算整机功能完成率。
