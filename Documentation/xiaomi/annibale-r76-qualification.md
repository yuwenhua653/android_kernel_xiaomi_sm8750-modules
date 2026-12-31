# Redmi K90 标准版 6.6 内核 R75 与 R76 离线核验

适用机型为 annibale（SM8750）。沿用 [R74](annibale-r74-qualification.md) 的两套清单和同一份 [6.6.144 内核](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/4628044c9dcb962255526aad065747cd72c247c3) 及[设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c)。

- [R75 源码](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/bd2a7227ae5e084909889061516f082c8c840e44) 包含调度依赖、候选 mi_game 和测试的改动。[ARM64 构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52915044707) 与[设备树构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52915044706) 使用 annibale-oss-build 分支。
- [R76 装配工具](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/23b4780c53541380b1239275f8b9ae7e8482396b) 复用 R75 的同批构建结果，增加可选 Recovery 清单、Android Make 交接和离线核验。未修改内核主仓、设备树或原厂镜像。
- 这些结果只供源码联编和离线检查。**不能直接刷入**。没有生成完整 ROM、init_boot、recovery 分区镜像或 AVB 签名。尚未在手机验证正常启动、Recovery、fastbootd、加密数据挂载或硬件功能。

## R75 调度与模块

sched_penalty 有两条 post 请求。将 msm_performance 从 vendor_dlkm 前移到 vendor_boot，保留单一正常加载位置。两份参考 ramdisk 都有该文件，显式加载清单都只在后期列出它。与参考清单的同名分区差异因此从 9 项增至 10 项。socinfo 和 qcom_pmu_lib 必须先于 sched_penalty。三套 Android 串行加载器都紧接着请求 sched_walt 和 msm_performance，后者比文本清单提前一位，排在 cpucp_fast 前。旧方案仅请求 sched_penalty 时即使缺失后置模块也可能返回成功。实际 PMU 就绪时间、事件计数与冷启动日志仍待检查。

候选 mi_game 在 FPS、开关、游戏组或采样偏移变化时清除旧窗口和调频请求，跨配置的在途样本会被丢弃。卸载时先停用采样再解除回调并同步等待。默认加载清单仍隔离 28 个候选。实装参数、组权限以及设备上调度效果均需进一步验证。

R75 的五份 Actions 归档已核对下载摘要。ARM64 内层 ZIP 的 SHA-256 为 `443858fdc8aa474933cc0b28d225eb1dd8bb2db81fd7892be6a1d1954bf0a825`，与编译日志一致。重验 694 个文件，含 485 个树内模块和 160 个外部模块。整体同名编译覆盖 628 / 629，mitee_dlkm 单独检查且不进入正常清单。

与 R73 相比，22,193 个导出符号及 CRC 不变。版本化导入从 33,512 条增至 33,513 条。mi_game 原有 15 条导入不变，新增内核提供的 __stack_chk_fail，导出 mi_set_flt_target_delta 的 CRC 仍为 `0x1fbdca79`。独立主机并发回归连续通过 100 次。R75 的 Image 与所有 .ko 的文件哈希均与 R73 不同。检查 ELF 的可执行分节，仅 mi_game 有差异。其余模块仍有构建 ID、调试路径或数据差异，须使用同一批次。

DTB 容器、四个 DTBO 容器及 32 份合并树的摘要与 R73 一致。用 libfdt 在本地重新合并并逐份匹配。电源与 SPU 检查通过。云端已使用 R74 扩展的显示时钟检查，32 份合并树合计拒绝 1,600 个错误配置。

## R76 恢复环境

| 参考方案 | 正常 vendor_boot | system_dlkm | vendor_dlkm | 正常总数 | Recovery 清单 | 加触控的 Recovery 清单 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AOSP 社区 TFA | 116 | 2 | 239 | 357 | 216 | 219 |
| AOSP 社区 SIA | 116 | 2 | 240 | 358 | 216 | 219 |
| 澎湃 4 扩展 TFA | 117 | 24 | 240 | 381 | 217 | 220 |
| 澎湃 4 扩展 SIA | 117 | 24 | 241 | 382 | 217 | 220 |

两种功放互斥。对照正常启动的两份 vendor 清单，AOSP 社区 TFA 和 SIA 分别装入 353 和 354 项同名模块（共 527 项），澎湃扩展分别装入 355 和 356 项（共 535 项）。与 R74 持平。

Recovery 清单以前述正常早期模块为前缀，额外的 100 或 103 份文件从同批已检查的 vendor_dlkm 模块逐字节复制。它们与正常清单共用 /lib/modules 的索引，保留原有 vendor_dlkm 提供者。表内 Recovery 数字不能再与正常总数相加。校验覆盖原始文件名、唯一模块身份、副本哈希、硬依赖、前置和后置软依赖、设备板级顺序及内建配置。拒绝 system_dlkm 作为 Recovery 副本来源。

- 通用 Recovery 清单包含 UFS、显示、电源键与音量键、USB 外设模式、ADSP 及电量读取所需驱动。固定 ROM 树中的六条音频 insmod 已由首阶段清单接管，避免依赖尚未挂载的 /vendor/lib/modules。单独补入与原厂 Recovery 字节一致的只读 modem 固件挂载表。保留原先的 USB 切换、背光、ADSP 启动与电池等待动作。
- 普通系统和关机充电使用各自的 Android 选表规则。本轮未生成 modules.load.charger。缺少专用清单时串行加载器回退至 modules.load。此项检查只涵盖选表。
- Recovery 触控实验默认关闭。额外三项是 spi_msm_geni、xiaomi_touch、goodix_core。开启后，ROM 补丁只在恢复环境的 vendor/etc/init 增加脚本。on boot 最多等两秒，再通过 enable_touch_raw 请求普通坐标模式。没有放宽 SELinux，也不改正常启动的 THP 路径。对应的 Goodix 配置与固件在参考 ROM 的 odm/firmware 下，未复制到恢复镜像。面板探测、固件、vendor_init 实际权限、控制器命令和触点回报均未验收。节点可先于回调出现，读回 0 也不能证明输入已生效。应检查 goodix_ts 的 ABS_MT_POSITION_X/Y 与 BTN_TOUCH。
- **恢复环境未完成充电适配。** 保留现有正常启动的充电策略和保护阈值。主泵实装 SC8585 或 SY6541 未明，Recovery 方案不主动加入泵驱动、降压及快充策略。JEITA 和充电温控所需的电流、电压等投票因此不全，初始化可能每秒重试。电池节点出现不代表能够安全充电，不能将此方案用于充电测试。

## 参考覆盖与复验

[社区内核清单](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules/vendor_boot) 取自 OS3.0.8.0.WPKMIXM，另一份取自 OS4.0.6.0.XPKCNXM 的 vendor_boot。两份 modules.load.recovery 分别为 422 和 430 行。各有两个重复项，按规范化模块名去重后是 420 和 428 项。这些名字都能同名编译。基础 Recovery 清单分别选中其中 208 和 209 项，开启触控后各多命中一个 SPI 模块。两份原清单都未列出两个触控模块。另有六项来自 recovery 独立加载的 ADSP 模块，以及两项源码依赖。选中范围仍是子集，不能据同名覆盖判定功能完整。

- 模块仓库 617 项和设备树仓库 26 项回归通过。模块测试使用实际原厂及生成的 EROFS 夹具和 bpfmt。通用 TFA、SIA 的两份 Actions 装配归档与本地独立装配比对，715 条安装记录及 24 份文本索引一致。
- 在主机使用 [AOSP](https://android.googlesource.com/platform/system/core/+/a3b721a32242006b59cb12bd62c9133632af3a2d/libmodprobe/)、[LineageOS 23.2](https://github.com/LineageOS/android_system_core/tree/eb2de7321317226bbc1951382b3171fa59bb4d1d/libmodprobe) 和[项目参照的 LineageOS 24](https://github.com/LineageOS/android_system_core/tree/65d661b1a536701e8b118be4e9728d7b5ca727c9/libmodprobe) 的选表与串行加载代码，使用测试替身记录插入请求，未向宿主内核插入任何模块。每个实现均回放四个产品配置、三种装配和三种引导模式，三个实现合计 108 次。三者结果一致，未见依赖逆序。普通启动与充电回退均未额外请求 Recovery 副本。
- 四个产品配置各做两种显示模式的基础 Recovery 镜像和一套原生显示的触控实验镜像，共 12 套。重读 boot、vendor_boot 的平台和 DLKM 两段、DTB、DTBO、两个 EROFS 分区。基础 Recovery 切换显示模式仅 DTBO 改变，原生显示加入触控仅 vendor_boot 改变。这里比较的是同批离线生成的六个镜像文件，独立的 ROM 转换补丁也包含触控脚本的变化。
- 八套原生显示交接目录均配套 983 个本地导出的 ARM64 UAPI 头文件。逐一核对交接清单的文件摘要，在[固定设备树](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale/tree/1ed1eccfa3f68e1ec440b7f5e87ac97dc89475fe) 执行 git apply --check --whitespace=error。澎湃扩展同样以该设备树验证。尚未在完整的 Android 产品上执行 Kati、Soong 和 SELinux 编译。

## 复现方法

在模块仓库根目录执行，使用全新的输出位置。KOUT 和 EXT 必须来自同一构建，保留构建记录中的文件路径。示例使用 AOSP 社区 TFA 清单。切换 SIA 时更换基础策略，不能混用功放配置。

```bash
python3 tools/prepare_annibale_oss_policy.py \
  --base Documentation/xiaomi/annibale-spu-tfa-partitions.json --output "$OUT/common-tfa.json"

python3 tools/stage_annibale_android.py \
  --kernel-out "$KOUT" --module-stage "$EXT" --policy "$OUT/common-tfa.json" \
  --depmod "$(command -v depmod)" --strip "$(command -v llvm-strip)" \
  --recovery --output "$OUT/common-tfa"

python3 tools/audit_annibale_oss_stage.py \
  --stage "$OUT/common-tfa" --verification "$EXT/verification.json" \
  --modules-builtin "$KOUT/modules.builtin" --recovery-reference "$AOSP_REF/modules/vendor_boot/modules.load.recovery"
```

- 只做正常启动时，去掉装配的 `--recovery` 和审计的 `--recovery-reference`。触控实验需同时给装配工具传 `--recovery --recovery-touch`。
- 澎湃扩展在生成策略时传 `--os4-services --os4-connectivity`，审计时传 `--os4-services --os4-connectivity-reference "$SYSTEM_REF"`，并将 Recovery 对照文件改为原厂 vendor_boot 提取的 lib/modules/modules.load.recovery。参考文件需保持字节原样，不能预先去重。
- 继续使用 [ramdisk 装配](../../tools/prepare_annibale_ramdisk_fragment.py)、[离线镜像](../../tools/build_annibale_native_images.py) 和 [ROM 交接](../../tools/prepare_annibale_rom_handoff.py)。工具检查标记、文件与哈希的一致性。最终 Android 构建仍需核对实际合并的 /lib/modules、Recovery 文件归属及 init 服务权限。不要把同批的正常、基础 Recovery、带触控 Recovery 三套目录交叉组合。
