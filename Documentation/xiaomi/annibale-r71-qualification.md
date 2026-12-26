# 红米 K90 标准版 R70、R71 双系统离线核验

设备为 annibale（SM8750）。延续 [R69](annibale-r69-qualification.md) 的澎湃 OS4.0.6.0.XPKCNXM 与 [AOSP 社区清单](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)。社区清单来自 OS3.0.8.0.WPKMIXM。以下结果不涵盖任意 AOSP ROM 的 init、HAL 和 SELinux 差异。两轮均未连接或刷写手机，产物不可直接刷机。

| 版本 | 内核 | 模块与构建配置 | 编译记录 |
| --- | --- | --- | --- |
| R70 | [7aaebba9f331](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/7aaebba9f33180ce8a9b4820097d44a915be1cc6) | [bedf22c01c51](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/bedf22c01c5140b8b69429fa9b8b129e5b195f9a) | [ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51892405025) · [设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51892405038) |
| R71 | [dfe51c37f885](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/dfe51c37f885e1350709e28e34c770ca21355039) | [ae859ea77182](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/ae859ea771821e3b62ac855556d65f88c1102412) | [ARM64](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51894879282) · [设备树](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51894879191) |

两轮共用 [设备树 d1f0ef4d8a4c](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c)。两次独立构建的 1 个 DTB、4 个 DTBO 容器及重新合成的 32 份设备树逐字节一致。8 个底板版本分别覆盖 TFA 和 SIA 功放、默认和原生显示模式。电源、温控、SPU 核验一致。没有修改充电参数或保护阈值，也没有从共用节点推断 SC8585 和 SY6541 的实际装机型号。

## 驱动改动与加载范围

R70 在四套常规方案的 vendor_dlkm 各加入两个监测驱动。R71 修复另一个隔离模块，保持常规清单不变。

- ADSP 休眠监测校验 SysMon 记录边界，四段共享内存全部就绪后才提供数据。串行处理 DSPPM 请求，发送端没有缓冲区时返回错误，回复最多等待 100 毫秒。断连和注销时回收请求、线程、定时器及引用。保留原有超时阈值，未开启额外 panic 或重启策略。
- LLCC 控制器在子设备初始化失败时回滚。性能监测处理寄存器读取失败，平衡时钟引用，在移除期间停止定时器和工作队列。定时采样移到可睡眠上下文，繁忙时可能合并采样，仍需验证实际采样间隔和功耗。默认不启动采样。
- DMOF 修复部分 CPU 请求失败时的回滚、CPU 热插拔和卸载时的工作线程与唤醒源回收。实时优先级与固件协议保留。继续单独试装。
- R71 的 GPU 转储热控驱动消除了卸载时对未设置的驱动私有数据的访问。通过设备托管资源按反序释放热控回调、设备树引用和 NVMEM。映射失败、短写或负错误不会把缓存提前更新为成功，重试相同状态仍会执行。现有 IMEM 写接口没有返回值，测试只验证调用顺序。未读取或写入手机的 SDAM、IMEM 或温控设备。

## 常规方案

| 方案 | vendor_boot | system_dlkm | vendor_dlkm | 合计 | 参考同名已装入 | 已编译未装入的参考模块 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AOSP 参考 TFA | 111 | 1 | 240 | 352 | 349 / 527 | 177 |
| AOSP 参考 SIA | 111 | 1 | 241 | 353 | 350 / 527 | 176 |
| 澎湃 4 TFA | 112 | 1 | 241 | 354 | 351 / 535 | 183 |
| 澎湃 4 SIA | 112 | 1 | 242 | 355 | 352 / 535 | 182 |

参考项以模块名去重。实读澎湃 4 的 vendor_dlkm 加载表有 547 行，去重后 385 项，加上早期 150 项共 535 项。每套方案有 13 个同名模块的分区与参照不同，另有 `qcom_pdr_msg`、`rfkill`、`sc8581` 三项在各自 vendor 参照之外。每套检查 814 条硬依赖、32 条软依赖，TFA 另有 159 条板级约束，SIA 有 160 条。与 R69 相比，去除两个新增项后其余模块分区及相对顺序保持一致。

## 匹配证据和隔离范围

[清单审计](../../tools/audit_annibale_board_gaps.py) 保留显式 OF 别名的统计，另查未导出的 ARM64 [匹配表](../../tools/annibale_of_tables.py)。后者只识别有完整对象边界、兼容字符串及零结尾的表，可能包含父设备或子设备查询。另由 [CoreSight 端点核验](../../tools/annibale_trace_endpoints.py) 对照 PrimeCell 硬件标识及源码掩码。每个功放家族核验 16 份合并树。

这两轮的四套方案均发现 17 个有明确 OF 别名的匹配项、26 个内部表匹配项、6 个另外的 AMBA 匹配项。按模块名取并集为 49 项。这些是已编译但未常规装入的板级候选。不同类型的证据可能重叠，其他构建不能直接相加。没有匹配到的模块仍可能是总线客户端、系统服务或其他模块的依赖。

[隔离工具](../../tools/qualify_annibale_isolated.py) 另纳入 7 个供应模块，即 `clk_dummy`、`clk_scmi`、`coresight`、`heap_mem_ext_v01`、`qce50_dlkm`、`stm_core` 和 `usb_f_qdss`。56 个不同模块分 22 组，部分分组共用供应方。只有 `clk_dummy` 和 `dcc_v2` 放在临时 vendor_boot，其余进入临时 vendor_dlkm。每组使用独立临时目录，校验模块来源、依赖、Android 索引、相对顺序和装入后的 ELF。不会实际加载模块或生成刷机镜像。

- PMIC GLINK 保留 I²C 子设备的两条别名，内部匹配表对应 3 个子节点。SPMI 调试组还要等 GLINK 的桥接子节点。熔丝状态、访问权限和通道在线状态均未从设备树推断。
- CoreSight 保留 27 处 atclk 引用。图中有 153 条启用输出，其中 10 条来自未确认驱动支持的外部输入。另有两条单向残留、一处双节点回环、一处禁用源选择和一处 CTI 引脚配置差异。没有据此启用硬件追踪。
- 调试时钟的 gxclkctl 提供方缺少 `#clock-cells`，与同名 syscon 分开记录。GLINK 探测父节点没有子节点。上述两项只核对当前描述。bootmonitor、IOMMU 调试和 TZ 日志组仅核对绑定身份和装配依赖。
- T1 输出电平、基带内存归还、虚拟机所有权、MPAM 缓存策略、固件回滚、休眠与唤醒均需独立实机证据。充电日志驱动使用 IPC 日志，没有原厂的 `__mca_log_info` 导入。该差异不能证明充电功能或功率。

## 验证记录

- 两轮各校验 5 份 GitHub 归档、内层清单的 694 个文件、485 个树内模块与 160 个外部模块。R70 有 33,498 条版本化导入，R71 有 33,502 条。相对 R69 的同工具链产物，R70 和 R71 的 22,193 个导出符号名称及 CRC 均未发生变化。R70 到 R71 只有 GPU 转储模块的导入符号集发生变化。28 个候选模块的 62 个导出和 39 条模块间引用也保持一致。
- R70 内层 ARM64 ZIP 的 SHA-256 为 `f220032772aba513da2d5d84f9ed3354a9bafd0054c33b4279d152a043fef207`。R71 为 `98aa8da7daa55f59324a85b67c7dad70fce47679fb928d425f9b4f7df63de5a7`。两者均与各自构建日志一致。
- 每轮 4 套方案分别复装两种显示模式，共 16 次离线镜像装配和回读。每套切换显示模式时仅 DTBO 不同。两轮各自的 TFA、SIA 通用归档和本地独立复装的模块摘要与索引一致。跨轮 12 份 `modules.load` 和对应的 `modules.dep`、`modules.alias`、`modules.softdep` 均逐字节相同。镜像未添加 AVB 签名。
- R71 用 4 套方案跑完 88 次独立临时试装，共核对 31,364 个模块文件实例。串行执行，进程内按源文件和工具摘要、源文件名和工具名复用 30,865 次已去除调试信息的结果。每次均重新验证同批次 ELF、来源、符号、依赖与实际安装清单。未加载任何隔离模块。
- 32 份合并树的隔离验证共拒绝 6,720 次错误注入。另有 ADSP 和 LLCC 的 2,304 次错误注入，以及 CPU 监测组的 896 次拒绝检查。这些是对树副本的测试。R70、R71 各自的四套 CPU 监测专项试装均通过。
- 核对原厂同名的 59 个重点模块，固件声明、模块参数名和权限一致。两项差异为上述充电日志依赖，以及 LLCC 多出的 SM6150 别名。Sun 平台别名不变。此项不包含驱动协议等价性或私有 ABI 的结论。
- 本地在 Clang 19.1.7 下试编 5 个改动对象。内核宿主测试在 GCC、Clang 下各 77 项。模块仓库最终 557 项通过，含 9 项手机侧检查的模拟测试。容器内 Clang 插桩使用 GCC 的 ASan 和 UBSan 运行库，未启用 Clang 专有的函数类型检查。两组均关闭本地泄漏检测。
- 补充的三组身份核验、ELF 低内存读取和串行试装工具在 R71 Actions 启动后完成。旧工具在并行处理大型 WLAN 模块时有进程被终止。改为只读映射和按需读取后，对同一批 645 个模块复核，5,463 条模块导出记录逐项一致。固定验证脚本的单进程峰值内存从约 725 MiB 降至 35 MiB，不含外部工具。随后串行复装 R71 的 8 套镜像，逐项比较优化前后的镜像和文件系统摘要、1,414 条模块安装记录和各分区索引，结果一致。补充工具未改内核、设备树、编译配置和常规加载方案。

同名覆盖仍为 628 / 629。唯一未进入常规同名构建的是 `mitee_dlkm`，两套 ABI 参照各核对 187 个匹配导入和 3 个导出，隔离编译后删除临时模块。28 个候选模块仍未常规装入，不能据此认为 ROM 私有接口已经等价。请保持内核、模块、版本及符号表同批配套。

[只读检查工具](../../tools/check_annibale_observers_runtime.py) 在一台授权 USB 手机运行相同版本时可用。执行 `python3 tools/check_annibale_observers_runtime.py`。仅核对内核版本、模块状态、驱动与设备的双向链接、OF 路径及电源管理目录。退出码 0 表示这些元数据齐全，1 表示目标不可用，2 表示证据不完整或不一致。权限不足保留未知。未打开调试节点，未采集日志内容。工具目前仅做过模拟测试。

## 离线复核命令

在模块仓库根目录执行。KOUT 和 EXT 分别指向同批构建的内核输出和外部模块目录，构建记录中的路径须与本地路径相符。KERNEL 和 DTS 分别指向配套内核及设备树源码，DT_IMAGES 指向含 32 份合并树的构建目录，STAGES 下是四套常规方案。先完成常规装配，再运行独立试装。

```bash
python3 tools/audit_annibale_board_gaps.py \
  --kernel-out "$KOUT" --module-stage "$EXT" --devicetrees "$DTS" \
  --dt-images "$DT_IMAGES" --stages "$STAGES"

python3 tools/qualify_annibale_isolated.py \
  --kernel-source "$KERNEL" --kernel-out "$KOUT" --module-stage "$EXT" \
  --devicetrees "$DTS" --dt-images "$DT_IMAGES" \
  --depmod "$(command -v depmod)" --strip "$(command -v llvm-strip)"
```
