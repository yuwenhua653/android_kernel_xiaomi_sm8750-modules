# 红米 K90 标准版 6.6 内核 R72 至 R74 离线核验

设备为 annibale（SM8750）。延续 [R71](annibale-r71-qualification.md) 的澎湃 OS4.0.6.0.XPKCNXM 和 [AOSP 社区参考清单](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)。社区清单使用 OS3.0.8.0.WPKMIXM 的模块，不能代表任意 AOSP ROM。

**当前候选为 6.6.144-4k-g4628044c9dcb 与 R74 装配工具。** 只核验到编译、模块装配、镜像回读和 ROM 补丁应用检查。未连接手机，未生成完整 ROM 或 init_boot，未做 AVB 签名。Actions 中的 ZIP 和本地预演产物都不可直接刷机。

| 版本 | 内核 | 模块仓库 | 云端构建 |
| --- | --- | --- | --- |
| R72 | [45a9dc6f8628](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/45a9dc6f8628fcfd45d8595002adb0e10800a92e) | [03c62502cb2a](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/03c62502cb2a00f98f6454f5ebf8a3a852cd980b) | [ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52067720639) · [设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52067720628) |
| R73 | [4628044c9dcb](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/4628044c9dcb962255526aad065747cd72c247c3) | [09abfcff999b](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/09abfcff999b9b692cf0d189394f7bb73f7683f9) | [ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52068740161) · [设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52068740144) |
| R74 | 沿用 R73 | [987a686c28f4](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/987a686c28f4c82ba50a53969f8ec1b7a9617427) | 用 R73 同批内核和模块在本地重新装配，未重复编译内核 |

三版共用[设备树 d1f0ef4d8a4c](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c)。R72、R73 两次独立构建各自的 DTB 容器、四个 DTBO 容器及 32 份合并树的摘要均与 R71 一致。原有电源和 SPU 核验保持通过。对照的 R71 预演不计入后文新产物的核验次数。

## 修复范围

- R72 修复 DP AUX 子设备命名和加入设备模型失败时的引用释放，配对 HDMI 音频启动后 ELD 约束失败的退出调用。常规方案增加 drm_dp_aux_bus、snd_soc_hdmi_codec、q6_dlkm、mac80211 和 libarc4。保留现有 Kiwi Wi-Fi 驱动。按 OF、平台、MHI 和 RPMsg 真实总线分别记录模块别名。
- R73 修复 camera、BIST、EVA、video、display 五个时钟驱动的运行时电源引用。设备已处于运行态时允许继续初始化，检查关键寄存器写入返回值，注册失败时释放引用。显示 MX 驱动注册失败会撤销主驱动注册。共用代码按电源轨记录临时电压请求，修复首个电压请求失败时的表索引越界，回滚已取得的电压和带宽请求。清理时清除失败恢复留下的 PM 错误。实际硬件反复拒绝撤销请求时仍需检查日志和寄存器状态。
- 四个多媒体时钟由 vendor_dlkm 移到 vendor_boot。R74 还将原有 dispcc_sun 排到 GCC、RPMh 时钟和供电、CRM 之后。显式检查主显示时钟和 MX 子节点。32 份合并树含两代 SoC，各 16 份。共核验 160 个主控制器、32 个 MX 子节点、672 个时钟输入和 352 个电源引用，拒绝 1,600 个错误配置。错误注入只作用于内存中的设备树副本。
- R74 修复 ROM 经 Android Make 重建时可能丢失的澎湃专用 modules.options。生成的片段校验同分区加载项与外部屏蔽表和选项的冲突。例如旧屏蔽表中的 llcc_perfmon 若保留，可能令模块加载脚本无法确认该模块。实际 Android Make 规则的相关片段做过离线验证，整套 Kati、Soong 和 SELinux 构建尚未执行。

## R74 装配清单

| 方案 | vendor_boot | system_dlkm | vendor_dlkm | 总计 | vendor 两份清单同名已装入 | 硬依赖 | 板级顺序约束 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| AOSP 参考 TFA | 115 | 2 | 240 | 357 | 353 / 527 | 816 | 176 |
| AOSP 参考 SIA | 115 | 2 | 241 | 358 | 354 / 527 | 816 | 177 |
| 澎湃 4 扩展 TFA | 116 | 24 | 241 | 381 | 355 / 535 | 840 | 176 |
| 澎湃 4 扩展 SIA | 116 | 24 | 242 | 382 | 356 / 535 | 840 | 177 |

每套还有 32 条软依赖。各自 vendor 参照中的同名分区差异从 13 项降为 9 项。原有 sched_penalty 对 msm_performance 的后置软依赖仍跨阶段，后者按正常加载表放在 vendor_dlkm。该时序需要冷启动记录。两种功放方案互斥，表中数字不能相加。

澎湃扩展需同时启用 `--os4-services` 与 `--os4-connectivity`。只加前者时总数仍是 359 和 360。后者只改变 system_dlkm，新增 22 个同批构建的蓝牙、NFC、VLAN、USB 网卡和串口模块。未覆盖手机蓝牙固件、Android 蓝牙协议栈、NFC 控制器或 HAL 的实机行为。r8152 声明的七个外接网卡固件在具体 ROM 中是否齐全仍待核对。

独立核对原厂 system_dlkm 的 78 个正常启动项。全部可同名编译，扩展方案装入 26 项，其中 24 项在 system_dlkm，zram 和 zsmalloc 沿用 vendor_boot 的单一提供者。已装入项核对了 2,016 个共有导入的 CRC、155 个原厂导出符号、11 条模块参数名及权限。r8152 多出一个 USB 别名，cdc_acm 多出三个。FTDI 的接口匹配范围有变化，仍未常规启用。其余 52 项只在临时目录做全清单依赖验证，每种功放均通过 76 项系统索引加两个早期提供者的检查，未把完整清单写入启动镜像。

## 构建和验证

- 两轮各验收五个 GitHub 归档。内层 ARM64 ZIP 摘要与各自编译日志一致，各重新核对 694 个文件的 SHA-256。每轮均为 485 个树内模块加 160 个外部模块。版本化导入分别为 33,503 和 33,512 条。与 R71 相比，22,193 个导出符号名称和 CRC 均保持一致。28 个候选模块的 62 个导出和 39 条相互引用也没有变化。
- R72 内层 ZIP 的 SHA-256 为 `800b692e87c044589028ccd41550b5080119cc7bdb092adc4b53d081e4efb727`。R73 为 `a17db7d19030973ec21e96c1e89308570ce9bdab7130006c12223e657add4e77`。
- R73 比 R72 多用 9 条导入，其中 clk_qcom 新增 4 项，五个控制器各新增 alt_cb_patch_nops。devres_find 在本次内核中有导出。未验证其他厂商裁剪过的 GKI 能提供全部导入，整套镜像必须保留同批配对。
- 本地对七个时钟相关 ARM64 对象重新编译，另复编 R72 的 DP AUX 和 HDMI 音频对象。R73 的 GCC 和 Clang 主机测试各通过 81 项，覆盖 138 个时钟探测场景、3 个显示注册场景、24 个共用时钟管理场景。主机使用 ASan 和 UBSan，关闭泄漏检测。R74 模块仓库 594 项通过，设备树仓库 26 项通过。
- R74 的八套镜像均完成离线回读。两种显示模式之间只有 DTBO 不同。澎湃扩展的 system_dlkm 为 11,264,000 字节，原厂镜像为 15,294,464 字节。镜像大小比较不能确认整套动态分区组剩余空间。
- 四套方案各用 983 个本地导出的 ARM64 UAPI 头文件和对应的原生显示镜像生成 ROM 交付目录。对[固定的参考设备树](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale/tree/1ed1eccfa3f68e1ec440b7f5e87ac97dc89475fe)通过 git apply --check，逐一回读交付清单。澎湃扩展也只在这份参考树上验证参数传递，尚未移植澎湃 init 或构建其完整系统。
- R72 与 R73 同样各完成八次装配与回读。三版共 24 次。两次云端构建分别比对 TFA 和 SIA 的通用归档，每轮与本地独立装配的 715 条安装记录及 24 份 modules.load、modules.dep、modules.alias 和 modules.softdep 文本索引一致。
- 完整同名编译覆盖仍为 628 / 629。唯一差项 mitee_dlkm 继续隔离，分别对照两种 ROM 的 187 条导入和三个导出。额外的 __sw_hweight32 由同批内核提供。没有将该模块装入常规方案。
- [隔离试装](../../tools/qualify_annibale_isolated.py) 使用 R73 联编产物、R74 装配工具及未启用连接扩展的四套基础方案。56 个不同模块分成 22 组，88 次试装全部通过，共检查 31,804 个文件实例。对 32 份合并树另外做了 6,720 次错误注入。试装在临时目录中完成，未实际加载模块。

## 复核方法

在模块仓库根目录运行。以 TFA 为例，SIA 需使用匹配的基础策略。KOUT、EXT 是 R73 同一批次的内核与外部模块目录，外部模块构建记录应仍能按原路径核对。SYSTEM_REF 是从指定原厂镜像只读提取的目录，包含原始 modules.load 与对应模块。该目录只用于对照，装入的文件全部来自源码构建。OUT 是独立的空输出目录。

```bash
python3 tools/prepare_annibale_oss_policy.py \
  --base Documentation/xiaomi/annibale-spu-tfa-partitions.json \
  --os4-services --os4-connectivity --output "$OUT/os4-tfa.json"

python3 tools/stage_annibale_android.py \
  --kernel-out "$KOUT" --module-stage "$EXT" \
  --policy "$OUT/os4-tfa.json" --output "$OUT/os4-tfa" \
  --depmod "$(command -v depmod)" --strip "$(command -v llvm-strip)"

python3 tools/qualify_annibale_system.py \
  --kernel-out "$KOUT" --module-stage "$EXT" --stage "$OUT/os4-tfa" \
  --system-reference "$SYSTEM_REF" --depmod "$(command -v depmod)"
```

若用四套方案运行 [板级清单审计](../../tools/audit_annibale_board_gaps.py)，澎湃扩展版需加 `--os4-connectivity-reference "$SYSTEM_REF"`。AOSP 参考方案不使用澎湃专用开关。

[只读时钟检查](../../tools/check_annibale_media_clocks_runtime.py) 供后续在已运行同版本内核且已授权 USB 调试的单台 annibale 上使用。执行 `python3 tools/check_annibale_media_clocks_runtime.py`。检查五个模块、六个设备的注册与绑定、OF 路径及 PM 状态。退出码 0 只表示这些元数据完整，1 表示目标不可用，2 表示证据不全、状态变化或不匹配。本次只有模拟测试，不能从它推断实际出流、功耗或显示效果。

## 当前实机边界

- 尚未确认主充电泵是 SC8585 还是 SY6541。共用节点与地址不能区分实装芯片，本轮未改变充电参数、探测策略或保护阈值。
- 新增的多媒体电源回滚路径需要实测冷启动、相机开关和切换、视频播放、熄屏及唤醒。蓝牙、NFC、USB 外设和两类功放还需对应的硬件、固件和 HAL。
- 仍有 28 个小米候选模块不在常规加载清单。MiTEE、动态分区、签名、恢复模式和加密数据挂载未完成实机验收。
