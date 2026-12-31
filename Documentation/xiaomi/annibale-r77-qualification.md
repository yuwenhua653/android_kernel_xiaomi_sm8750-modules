# Redmi K90 标准版 6.6.144 触控与恢复环境核验

适用于 annibale（SM8750）。沿用 [R75、R76](annibale-r76-qualification.md) 的内核、设备树和参考清单。**仅供源码联编和离线检查，不能直接刷入。** 未生成完整 ROM、init_boot、独立 recovery 镜像或签名包，未验证真机启动、fastbootd、触控及充电。

| 范围 | 版本与结果 |
| --- | --- |
| 驱动和首阶段装配 | [0f65fd1](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/0f65fd1d8c3797d6a792da3f9bfaa4a222329610)，通过 [ARM64 编译](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52972170510)及[设备树核验](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/52972170502) |
| Android Make 交接补充检查 | [fbe4773](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/fbe4773efb1023d5cfadea9e609934632d482987)，仅改装配工具和测试，使用上一行的编译产物在本地验收 |
| 基线 | [内核 4628044](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/4628044c9dcb962255526aad065747cd72c247c3) 和[设备树 d1f0ef4](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c) |

## 修复与边界

- **Recovery 触控默认关闭。** 使用 `--recovery --recovery-touch` 时，首阶段的 `modules.options` 只含 `options goodix_core recovery_coords=1`。普通启动不在首阶段请求触控副本，后续从 vendor_dlkm 使用默认参数。取消 R76 的开机写入脚本，避免节点先出现、回调尚未注册时误报成功。装配会拒绝参数缺失、类型错误、重复配置、早期和后期参数冲突。对外部 ROM 的关机充电清单检查两种 ramdisk 变量，触控实验开启时只接受普通早期清单内的文件名。
- **控制器初始化。** 仅为对应的 Berlin D SPI 节点启用。驱动使用控制器常驻固件，检查通信、版本、IC 信息和 PID，不在这条路径请求外部固件、刷写配置或启动升级任务。关闭原始帧和开启坐标的命令成功、输入和面板注册完成后才启用中断。唤醒、ESD 恢复和控制器请求复位时重新设置坐标输出。板级实测仍要确认常驻固件的 PID 与传感器 ID、指尖坐标方向与倍率、抬手、熄屏后唤醒和长时间待机。
- **共享触控路径。** 修正十指报文尾部多读两字节、输入设备释放、命令失败时缓存误报和供电错误回滚。上电失败仅撤销已成功开启的电源，保留第一个错误。主机模拟 SPI 和输入设备，覆盖命令失败、十指最大帧、坐标倍率、复位、唤醒、两路电源和 GPIO 故障。没有连接控制器。
- **Recovery 充电仍未验收。** 复现了缺少降压与快充策略时，JEITA 和充电温控各连续 60 次请求一秒后重试。仅恢复降压投票后，温控仍无法就绪。将这两个依赖不齐的客户端与其策略一同排除在 Recovery 清单外，保留电量读取、连接器防烧和过压过流监测模块。普通系统的充电清单与保护阈值未改。当前无法确定实装主泵是 SC8585 还是 SY6541。清单不能证明硬件已经停止充电，也不能证明保护已生效。不要用这套 Recovery 试充。
- **候选 mi_schedule。** 在回调进入筛选前记录采样窗口，持锁记账前再次匹配。重选同一 UID 或切换后返回时，丢弃上一窗口的在途样本。主机故障注入中，新窗口只有 20 毫秒里的 1 毫秒负载，旧样本不再将 50‰ 推高到 1000‰，后续真实高负载仍可触发请求。此模块保持候选状态，未加入普通或 Recovery 启动清单。

## 同批产物与对照结果

5 份 GitHub Actions 归档逐份核对 SHA-256。ARM64 内层 ZIP 的 SHA-256 为 `f7f6c1ce7e247277b00145817e803d66ce6c0073ccaecf359d4e4e87dfa9bdca`，与编译日志一致。复核清单内 694 个文件、7 个内核输入及依赖图，版本为 `6.6.144-4k-g4628044c9dcb`，树内 485 个模块，外部 160 个。原厂正常启动清单同名覆盖 628 / 629，余下的 mitee_dlkm 保持隔离，独立接口核验结果与 R75 相同。

与 R75 对比，22,193 个导出符号及 CRC 不变。模块版本化导入从 33,513 条增至 33,518 条。goodix_core 新增 param_ops_bool、strcmp、synchronize_irq，xiaomi_touch 新增 destroy_workqueue、sysfs_emit。这三个模块原有导入的 CRC 与直接模块依赖不变。对比 645 个 ARM64 模块的 ELF 可执行分节，只有 goodix_core、xiaomi_touch、mi_schedule 有差异。两批 Image 和全部 .ko 的文件摘要均不同，不能跨批混装。

本地用 libfdt 将 8 个基础树与 2 种功放、2 种显示选择重新合并。全部 32 份结果逐一匹配 Actions，DTB、4 个 DTBO、合并结果、电源和 SPU 验证记录均与 R75 一致。每份合并树只有一个启用且使用 Annibale 固件名的 Goodix 节点，SPI 地址、配置名及 THP 配置名一致。设备树不能证明触控芯片上的实际固件版本。

## 装配与主机加载回放

| 方案 | 正常 vendor_boot | system_dlkm | vendor_dlkm | 正常总数 | 基础 Recovery | 开触控的 Recovery |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AOSP 参考 TFA | 116 | 2 | 239 | 357 | 214 | 217 |
| AOSP 参考 SIA | 116 | 2 | 240 | 358 | 214 | 217 |
| 澎湃 4 扩展 TFA | 117 | 24 | 240 | 381 | 215 | 218 |
| 澎湃 4 扩展 SIA | 117 | 24 | 241 | 382 | 215 | 218 |

- 4 套策略各验证普通、基础 Recovery、带触控 Recovery，共 12 次装配。每种策略在三种装配中正常启动的模块与顺序完全一致。两套通用清单与 Actions 的 715 条安装记录、模块文件和 24 份索引逐一比对一致。28 个候选模块都编译通过，未加入上述清单。
- 逐份比较 R76 与 R77 的 8 份 Recovery 清单，仅少两项未就绪的充电客户端，其余模块顺序保持一致。Recovery 使用正常首阶段清单作为前缀。基础方案再复制 98 个同批 vendor_dlkm 模块，触控方案再增加 spi_msm_geni、xiaomi_touch、goodix_core。表内 Recovery 总数不能和正常总数相加。两份参考 Recovery 清单分别有 420 和 428 个唯一名字。基础方案同名命中 206 和 207 项，带触控方案命中 207 和 208 项。
- 使用[固定的 Android 加载器代码](https://github.com/LineageOS/android_system_core/tree/65d661b1a536701e8b118be4e9728d7b5ca727c9/libmodprobe)和测试替身回放 R77 索引。84 次串行覆盖普通、强制普通、充电回退、Recovery 和 vendor 后期加载，包括命令行与 bootconfig 选表。只有 4 次触控 Recovery 收到 `recovery_coords=1`。12 次后期加载均使用默认参数。另对带触控方案回放 36 次并行请求，12 次 Recovery 收到参数，另外 24 次普通和充电回退没有请求 Goodix。测试未向主机插入模块。并行加载不能据此保证板级顺序，生成的 bootconfig 仍选择串行。
- 在 527 项 AOSP 参考清单中，TFA 和 SIA 分别同名装入 353 和 354 项。在 535 项澎湃扩展参考清单中分别装入 355 和 356 项。逐一检查未装入的模块，在每套方案的 16 份设备树中，各有 17 项公开 OF 别名、26 项内部匹配表能匹配所有组合中的启用节点。此结果只反映匹配关系，无法判断硬件是否存在、固件是否就绪或是否应该随系统启动。保留原有加载策略。

## 镜像与复验

- 模块仓库 625 项、内核主仓 81 项和设备树仓库 26 项回归通过，无跳过。文件系统测试使用原厂和 R77 本地生成的 vendor_dlkm 镜像。触控与调度相关的 13 项主机测试分别以 GCC 和 Clang 运行，故障注入测试启用 ASan 与 UBSan，本地未启用 LeakSanitizer。使用真实旧版 goodix_core 模块复验，开启触控实验时拒绝旧模块，R77 模块可通过检查。
- 4 套策略分别选择默认或原生显示，再分别配置基础或带触控 Recovery，共 16 套。每套核对 boot、vendor_boot 两个 ramdisk 片段、DTB、DTBO、system_dlkm 和 vendor_dlkm。对两个 EROFS 分区重读文件内容、属主、权限和标签。相同配置下，切换显示模式只改变 DTBO。加入触控只改变 vendor_boot，四种策略均增加 319,488 字节（312 KiB）。两种功放不可混用。
- 对照基础与带触控方案的 DLKM 片段，新增文件仅为 spi-msm-geni.ko、xiaomi_touch.ko、goodix_core.ko 和 modules.options。原文件中仅 modules.alias、modules.dep 和 modules.load.recovery 的内容改变。未改首阶段普通 modules.load。
- 8 套原生显示方案各使用同版本源码导出的 983 个 ARM64 UAPI 头文件，复核 ROM 交接目录的文件清单、摘要和大小。在[参考设备树](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale/tree/1ed1eccfa3f68e1ec440b7f5e87ac97dc89475fe) 执行 `git apply --check --whitespace=error`。同一产品启用或关闭触控时转换补丁一致，差异在交接目录的板级配置和模块文件中。尚未进行完整 Android 产品的 Kati、Soong、SELinux 和分区签名构建。
- 复现沿用 [R76 方法](annibale-r76-qualification.md#复现方法)，必须使用本轮同批内核与模块、当前装配工具和全新输出目录。默认不加 Recovery。基础版本传 `--recovery`，触控版本同时传 `--recovery --recovery-touch`。在完整产品中检查最终的 /lib/modules 目录和 bootconfig。若进入真机验收，应记录 goodix_ts 的 ABS_MT_POSITION_X、ABS_MT_POSITION_Y、BTN_TOUCH 及熄屏唤醒前后的事件。仅参数读回、输入节点出现或控制器识别成功都不足以确认触控正常。
