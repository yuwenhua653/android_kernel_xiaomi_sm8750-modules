# Redmi K90 标准版 6.6.144 R78 离线核验

适用机型为 annibale（SM8750）。以 [R77](annibale-r77-qualification.md) 模块仓库 `0cef70852f7384c77a653a8b434b2215cf06dbdf`、内核 `4628044c9dcb962255526aad065747cd72c247c3` 和设备树 `d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c` 为基线。

**仅用于源码集成。** 未连接手机，未验证开机、Recovery、fastbootd、触控、指纹或充电。Recovery 触控仍需显式选择。未判定实装主泵是 SC8585 还是 SY6541，未改保护阈值或启用新的充电路径。不要用此版本试充或跨批替换模块。

## Goodix 触控

- 坐标模式逐次清理中断事件，状态包不再重报旧触点，未知请求不会重放复位。上报时保留原始坐标。普通系统默认的 THP 原始帧通路保留。
- 拒绝重复指号、无效指号以及缩放后超出面板轴范围的整帧。失败时保留上一帧有效触点和指纹按压状态。强制释放清空触点位图和两个按键状态。试验覆盖原点、面板上限 115600 × 251000、第二个触点越界、十指以及重复唤醒。
- 原来的 26 字节预读覆盖偏移 0 至 25。亮屏双指 0x88 报文的覆盖面积在偏移 26，原先可能读到上一帧第三指的 X 低字节。现仅在普通坐标模式的此类报文补读 1 字节。读取失败时面积置零，仍上报校验成功的触点。模拟序列覆盖三指转双指、面积 70、读失败、面积 72 和抬手。此项依据驱动已有格式，需实机核实控制器返回值。
- GPIO、IRQ 映射和 pinctrl 供应方尚未就绪时保留延迟探测。IRQ 映射移至上电前。普通模式在第二阶段完成后再注册通用通知、设置唤醒和创建调试节点。失败时释放已获取的闲置供电资源，避免重试时反复申请。未调整电压或固件升级策略。

## 本地 ARM64 联编

保留 R77 的内核 Image、vmlinux、Module.symvers 和 485 个树内模块。由同一内核源码与原配置重新准备构建目录，使用 Debian Clang 19.1.7 联编 160 个外部模块。R77 的 Actions 使用 Android Clang 18。配置差异为工具版本字段和编译器对 COUNTED_BY 的支持。本地未重编 Image，不以此替代完整 Actions 构建。

- 最终编译用独立干净目录，内核版本为 `6.6.144-4k-g4628044c9dcb`。WLAN 的 BTF 生成曾以 137 退出。将中间对象和 WLAN 的 BTF 临时文件移到磁盘，核验摘要后单任务续编并还原中间对象。保留原 pahole 参数、BTF 和严格 modpost。核对 7 个内核输入、645 个 ARM64 模块、33,516 条版本化导入和硬依赖图。
- 与 R77 比对，22,193 个符号的导出方名称及 CRC 一致。Goodix 新增 devm_regulator_put。另有 3 个未修改源码的模块各减少一个导入，分别为 cameralog 的 __copy_overflow、msm_video 的 strlcat 和 qca_cld3_kiwi_v2 的 __netdev_alloc_frag_align。共同导入的 CRC 和直接模块依赖一致。两轮本地编译间，调整 IRQ 和注册顺序后，仅 goodix_core.ko 的可执行分节发生变化。
- 澎湃扩展模式原先将输出目录末尾固定为 kernel，导致合法的 O= 目录被拒绝。现从 rfkill、libarc4、zram、zsmalloc 的路径校验统一的内核输出根目录，再逐一验证 22 个连接模块的相对路径。同名模块来自其他构建树时拒绝交接。

## ROM 交接

`check_annibale_vendor_runtime.py` 现在按普通启动清单确定模块归属。Recovery 只能复用清单明确列出且与 vendor_dlkm 内容一致的副本。检查文件、ELF 名称、vermagic、共享导入符号 CRC、依赖、参数、首阶段顺序和索引。完整的符号提供者及 CRC 核验仍在编译阶段完成。

对 [参考设备仓库](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale/tree/1ed1eccfa3f68e1ec440b7f5e87ac97dc89475fe) 使用下列命令。路径可替换为各自的独立目录。交接目录由 `prepare_annibale_rom_handoff.py` 生成，需保留同级的 manifest.json、validation.json 和转换补丁。

```bash
python3 tools/prepare_annibale_continuation.py \
  --reference ../device-reference \
  --handoff ../rom-bundle/handoff \
  --output ../device-annibale-r78 \
  --report ../device-annibale-r78.json
```

生成结果已经包含设备端转换和原有网络、相机及系统服务改动。交接目录仍需单独安装，不要重复应用转换补丁。不传 `--handoff` 可沿用旧流程。输出设备目录必须尚未创建，报告应保存在以上目录之外。

下表使用 R77 的实际内核和模块检验工具的向后兼容性。每行各测普通启动、基础 Recovery 和带触控 Recovery。后两列均含前缀中的普通早期模块，不能与普通列相加。

| 装配方案 | 普通模块 | 基础 Recovery | 带触控 Recovery |
| --- | ---: | ---: | ---: |
| 通用 TFA | 357 | 214 | 217 |
| 通用 SIA | 358 | 214 | 217 |
| 澎湃扩展 TFA | 381 | 215 | 218 |
| 澎湃扩展 SIA | 382 | 215 | 218 |

12 组均检查原生显示镜像的离线装配、ROM 转换补丁、983 个 UAPI 头文件、27 份 Blueprint 及设备端 init 的显式模块操作。普通模式 51 条本地文件引用，Recovery 52 条。新增引用为充电固件挂载表。普通模式文件与旧转换结果逐字节相同，Recovery 仅改变 BoardConfig.mk、device.mk 和 init.recovery.qcom.rc，移除 6 条重复的音频 insmod。两组厂商 SQL 清单及两条本地数据库模块引用已核对声明，未用实际厂商文件生成数据库。未进行完整 vendor、Soong、Kati、SELinux 和分区签名构建。

## R78 装配复验

本地联编的 160 个外部模块与上述内核输入重新完成 12 种模块装配。逐套重建并回读 boot、双片段 vendor_boot、DTBO 和两份 EROFS DLKM 镜像，复核交接文件及生成的设备端源码。每套设备端源码与同配置的 R77 转换结果逐字节一致，内核模块文件另行核验。四种策略的分区列表和加载顺序关系与 R77 完全一致。按表中顺序，加载顺序关系分别为 1,026、1,027、1,050 和 1,051 条。

四组带触控 Recovery 的 goodix_core.ko 与各自 vendor_dlkm 中的文件逐字节一致。普通首阶段清单不含 goodix_core，Recovery 专用选项仅在带触控的 4 组出现。该次本地装配使用的精简版 goodix_core.ko 为 583,888 字节，SHA-256 为 `5e62a8d7df68c089e4af0e2ec24aea86f4bf7e8dfba043ab301b1e3e71720ec3`。此摘要仅识别本地核验样本，不用于验证其他工具链的构建。

## 测试与读回

模块仓库 649 项、内核 81 项、设备树 26 项，共 756 项回归通过，无跳过。EROFS 测试分别使用原厂镜像与本地 R77、R78 镜像进行对照。10 项触控相关用例另用 GCC 和 Clang 各运行一次，Goodix 回放开启 ASan 和 UBSan，关闭 LeakSanitizer。SPI、输入设备和错误均由主机模拟。

只读诊断脚本为 `tools/capture_annibale_boot_readiness.py`。它只在单台已授权设备或可见 Recovery 上读取指定信息，遇到机型冲突时停止硬件采集。输出区分系统启动阶段、Recovery、可观测的 fastbootd 和关机充电，检查触控模块摘要、参数、输入设备名和功放驱动配对。工具不收集原始触摸事件、不访问充电芯片寄存器，不自动刷机。模拟 ADB 验证了普通、Recovery、sideload、未授权和离线五种状态。设备节点、驱动绑定和参数读回均不能证明硬件工作正常。
