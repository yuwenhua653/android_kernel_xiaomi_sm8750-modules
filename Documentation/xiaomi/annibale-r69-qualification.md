# Redmi K90 标准版 R69 双系统核验

适配机型为 annibale（SM8750），版本为 `6.6.144-4k-g67ad7334f993`。延续 [R68](annibale-r68-qualification.md) 的澎湃 OS4.0.6.0.XPKCNXM 与 [AOSP 社区参照](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)。社区参照来自 OS3.0.8.0.WPKMIXM，结果不覆盖其他 ROM 的 init、HAL 和 SELinux 差异。当前仅验证离线产物，未进行启动、通话或充电测试。请勿将测试产物直接刷机。

[内核 67ad7334f993](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/67ad7334f993b6d35489ada481e06c2c44838ce3) · [模块 2cd4f7e38d22](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/2cd4f7e38d22bc2d7ccd2721d2946a0e2190e69e) · [沿用设备树 d1f0ef4d8a4c](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c) · [ARM64 构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51751532450) · [设备树构建](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/51751532473)

## 三个新增的常规加载项

- `glink_pkt` 在 GLINK、共享内存传输和远端处理器驱动之后加载。核对 [17 个端口](../../tools/annibale_ipc.py) 的通道名、设备名、远端和最后一次关闭行为，包含两路 IMS、两路 QMC 和蓝牙控制。信号通知与端点销毁使用同一把锁，注销通道后再释放驱动资源。
- 保留普通读写和原有映射接收 ioctl 结构。映射读取使用当前文件的私有页面，按需分配并计入内存开销，成功复制后就归还传输缓冲区。接收确认会清零对应页面。重新建立端点后，下一次映射请求会清理上一轮的占用记录。此实现增加一次数据复制，吞吐、延迟、内存峰值及功耗待实测。
- `boot_stats` 读取 IMEM 启动计数和 32,768 Hz MPM 睡眠计数。映射前校验两段资源，失败时释放已取得的节点引用和映射。`msm_show_epoch` 对休眠和恢复回调进行成对注册与注销，第二个注册失败时回滚第一个并等待已经开始的回调结束。

## 装配结果

两种显示模式分别试装。每套相对 R68 增加上述三个 vendor_dlkm 模块，原有模块的分区和相对顺序不变。每套检查 811 条硬依赖与 32 条软依赖，没有发现顺序错误。两套澎湃方案额外装入 `dynamic_readahead`、`miscore`。

| 方案 | vendor_boot | system_dlkm | vendor_dlkm | 合计 | 装入的参考同名项 | 已编译但未装入的参考项 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AOSP 参考 TFA | 111 | 1 | 238 | 350 | 347 / 527 | 179 |
| AOSP 参考 SIA | 111 | 1 | 239 | 351 | 348 / 527 | 178 |
| 澎湃 4 TFA | 112 | 1 | 239 | 352 | 349 / 535 | 185 |
| 澎湃 4 SIA | 112 | 1 | 240 | 353 | 350 / 535 | 184 |

每套均有 13 个已装入的同名模块所在分区与对应参考不同。各套另有 `qcom_pdr_msg`、`rfkill` 和 `sc8581` 三个模块在各自参考 vendor 集合之外。参考表内唯一没有常规同名构建的仍是 `mitee_dlkm`。隔离编译对两套参照各匹配 187 个导入与 3 个导出，随后删除临时模块。含 system_dlkm 的原厂全集维持 628 / 629，正常 vendor 清单并集维持 542 / 543。候选项也计入同名源码，不能据此推断功能等价或整机完成率。

## 哪些缺项确实匹配设备树

[逐项核对工具](../../tools/audit_annibale_board_gaps.py) 重新验证 ELF、模块清单及 32 份合并树。按功放各取 8 个底板版本、2 种显示模式。下表对每套已编译但未装入的参考项进行互斥分类。

| 方案 | 16 份树均匹配启用节点 | 有明确 OF 别名但未匹配 | 无明确 OF 别名 |
| --- | ---: | ---: | ---: |
| AOSP 参考 TFA | 18 | 40 | 121 |
| AOSP 参考 SIA | 18 | 39 | 121 |
| 澎湃 4 TFA | 18 | 41 | 126 |
| 澎湃 4 SIA | 18 | 40 | 126 |

四套的 18 个明确匹配项相同。这 18 项仅指有设备树匹配证据的未装入模块，不能据此排除其余缺项。其中 8 个属于 MPAM 和 LLCC，2 个属于基带共享内存，3 个属于 CoreSight。其余为 `gpio_mi_t1`、`gh_tlmm_vm_mem_access`、`pmic_glink_debug`、`spmi_pmic_arb_debug` 和 `qcedev_mod_dlkm`。仍需独立确认硬件使用条件、权限和上层消费者。没有明确别名也可能需要驱动，例如 DMOF 和 ADSP 休眠监测的目标平台绑定只在驱动匹配表中出现。

[隔离试装工具](../../tools/qualify_annibale_isolated.py) 将 14 个模块分成 5 组，在四种方案上分别试装。它不加载模块，也不改变常规方案。

| 组别 | 数量 | 仍需核验 |
| --- | ---: | --- |
| 基带共享内存 | 3 | DMA 归还、共享内存所有权、基带重启 |
| MPAM 和 LLCC | 8 | 缓存策略、固件回滚和功耗 |
| T1 GPIO | 1 | GPIO 46、146、147 的上电和重启电平 |
| ADSP 休眠监测 | 1 | 异常休眠触发的恢复或 panic 策略 |
| DMOF | 1 | 每 CPU 工作线程、唤醒源和 CPU 热插拔清理 |

## 实机只读核对入口

连接一台已授权的 annibale，在模块仓库根目录运行 `python tools/check_annibale_ipc_runtime.py`。[核对脚本](../../tools/check_annibale_ipc_runtime.py) 读取 4 个传输相关模块和本轮 3 个新增模块的初始化状态，把 17 个字符设备的主次设备号与对应的 `/sys/class/glinkpkt/*/dev` 逐个比较。只查询设备元数据，不打开通信端口，不采集通信内容、日志或序列号。ADB 连接错误或机型不符返回 1，无法读取或不一致返回 2。权限不足不能判定模块缺失。返回 0 仅说明读到 7 个 live 状态、17 组设备号匹配且不重复，通话和蓝牙仍需实测。

当前没有主充电泵的实机芯片识别记录。不能从节点名、驱动名或 I²C 地址判定 SC8585 和 SY6541。本轮未修改充电电压、电流或保护阈值。28 个候选模块仍未进入常规装配，MiWiLL、MIST、MATT 及调度等私有接口的差异仍在。

## 复验方法与范围

- 本地内核仓库在 GCC、Clang 下各运行 72 项测试。模块仓库 496 项、设备树仓库 26 项测试通过。模块仓库另用 GCC、Clang 各跑 72 项前置检查。宿主 C 测试启用 ASan、UBSan，未启用泄漏检测。运行状态工具使用模拟 ADB 响应测试，未连接手机。
- 检查 8 份原厂与 32 份源码合并树，拒绝 960 次 IPC 配置错误注入。监测器检查另拒绝 896 次异常配置，隔离试装拒绝 448 次异常配置。互换 TFA 与 SIA 输出目录也会被核验工具拒绝。
- 设备树构建成功。重新应用 GitHub 的 5 个容器，32 份合并树与本地逐字节一致，电源、温控和 SPU 检查结果一致。
- 缺项统计、隔离试装扩展、运行状态工具及其专项测试在启动 Actions 后补充，未改变构建输入、设备树或常规加载方案。
- 本地 Debian Clang 19.1.7 与云端 Android Clang 18 各编出树内 485 个和外部 160 个 ARM64 模块。严格 MODPOST 通过，两批分别核对 33,476 和 33,479 条版本化导入。所有模块的名称、硬依赖、软依赖、固件声明、别名与许可证集合一致。
- 两批 22,193 个同名导出符号中，131 个 CRC 不同，分别来自 cfg80211 的 116 个、内核本体的 14 个与 mac80211 的 1 个。28 个模块使用了存在差异的导入。两批的编译器、链接器、pahole 版本和 `CONFIG_CC_HAS_COUNTED_BY` 有差异。必须使用同一批内核、模块和符号表。
- 云端 28 个候选模块间的 39 条引用均由本批源码提供。按名称和 CRC 交叉比对原厂或社区参考模块的导出接口，澎湃 4 匹配 31 / 140，AOSP 参考匹配 26 / 243。这是单独的兼容性检查，与上面的跨编译器比较不同。
- 校验全部 5 份 GitHub 归档的摘要。内层 `annibale-oss-ARM64-NOT-FLASHABLE.zip` 的 SHA-256 为 `cbf6505c79dbc4e407fb9e1e8b9ce005990bc61a04a0b587b406221439468447`，与构建日志一致。逐项检查清单中的 694 个文件，并解开 TFA 和 SIA 两份通用模块归档核对安装位置与依赖。

## 云端产物独立复装

从已核验的云端归档取出内核、模块和符号表，校验构建输入与来源。只在临时目录重定位原有绝对路径。使用本轮云端 DTB、DTBO 容器和本地参考镜像布局，独立复装两套 ROM 方案、两种功放、两种显示模式。8 套离线镜像均通过装配和回读，切换显示模式只改变 DTBO。

四套方案的三个分区共 12 份 `modules.load` 与本地逐字节一致。`modules.dep` 的左侧路径顺序和右侧依赖集合也一致。每套只有 `vendor_dlkm` 的 `mca_business_charger_comp` 一行存在依赖排列差异。`mca_lpd_detect` 与 `mca_connector_antiburn` 在这一行中交换位置，二者互不依赖，在加载清单中分别位于第 39 和第 64 位，均先于充电组件加载。

两批的监测器、20 次隔离试装和未装入模块的逐项分类报告一致。没有将任何候选项自动转入常规装配。没有写入分区、增加 AVB 签名或发布刷机包。整机启动、待机、显示、相机、快充、通话和无线连接仍需实机验证。
