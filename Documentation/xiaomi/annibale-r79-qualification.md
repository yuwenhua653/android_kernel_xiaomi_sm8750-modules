# Redmi K90 标准版 6.6.144 R79 适配记录

适用于 annibale（SM8750）。R78 模块仓库基线为 [441b232](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/commit/441b232de0a81ddbe450083a1dd2c457934e4627)，内核为 [4628044](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/4628044c9dcb962255526aad065747cd72c247c3)，设备树为 [d1f0ef4](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-devicetrees/commit/d1f0ef4d8a4ca47790bf7a918bf5eca17c25e30c)。

**仅供源码集成和离线检查。** 本轮未连接手机、未改动充电阈值、未生成完整 ROM 或签名刷机包。没有确认实装主泵型号，不要据此试充。用户空间、真机开机、指纹、触控坐标、休眠唤醒、Recovery 和 fastbootd 均待实机验证。

## 驱动改动

- Goodix Berlin D 复位时分别检查 GPIO 拉低和拉高。复位失败不再继续配置坐标。启用 Recovery 坐标模式时，若控制器请求复位失败，先停中断，再由工作队列恢复。没有周期性 ESD 检测能力时只补一次延时恢复，失败后等待面板下次休眠唤醒。同步取消和等待 IRQ 完成均在中断处理线程外执行。普通系统保留 THP 通路。
- 保留 MCA 充电服务以提供电池信息并分发事件。在明确不含降压策略的有线 Recovery 中，服务检测到该策略缺失时结束本轮等待。普通系统仍等待延迟注册，已注册但未就绪的策略仍按 250 毫秒重试。模块参数默认关闭，加载后只读。
- 在同一父节点下仅有一个已启用的 `mca,business_charger`，且 `support-wls` 明确为单个零值时，单电量计过压监测不再因缺少无线接口跳过有线样本。其它情况保留无线检测。电量计、供电状态读取报错时保持上次有效告警，避免把未写入的电压当作正常读数。关机和驱动移除时清理已创建的 sysfs 入口并同步停止监测任务。原有阈值、迟滞和断开后的告警处理不变。
- USB 在线状态为最近的有效 GLINK 读数，快充标志及部分超范围读数可能来自缓存。Recovery 缺少消费过压事件的充电策略，产生事件并不代表已停止充电。完整回放范围见内核仓库 `Documentation/xiaomi/annibale-wired-monitor.md`。

## Recovery 装配

沿用 [R78](annibale-r78-qualification.md) 的普通启动、`--recovery` 与 `--recovery --recovery-touch` 三种装配模式。按实际复制到首阶段的 ELF 参数决定是否加入 `recovery_no_buck`。旧版充电模块不接收未知参数，参数类型错误、重复选项、出现降压策略、晚期重复传参或多出的关机充电清单会使检查失败。独立产品提供的关机充电清单只能引用普通首阶段已包含的模块。

| 模式 | 首阶段 modules.options | 普通系统 vendor_dlkm |
| --- | --- | --- |
| 普通 | 无 | 不传 Recovery 参数 |
| 基础 Recovery | `options mca_business_charger_comp recovery_no_buck=1` | 不传 Recovery 参数 |
| 触控 Recovery | `options goodix_core recovery_coords=1` 和上一行的 MCA 选项 | 不传 Recovery 参数 |

## 主泵与实机信息

`tools/annibale_pump_identity.py` 仅离线解析来自同一台设备同一次启动的内核或 MCA 文本记录。采用已核对的 OS4.0.6.0.XPKCNXM 和 OSS 驱动日志格式，只认主泵角色及特定检测行。I²C 地址、设备树标签、驱动绑定、从泵和通用探测成功均不足以确定型号。冲突或无数据时型号保持 unknown。识别到 SY6541 也不能说明独立驱动已完成初始化。

```bash
python3 tools/annibale_pump_identity.py < saved-kernel-log.txt
```

`tools/capture_annibale_boot_readiness.py` 增加只读检查。若在普通系统或关机充电模式读到 `recovery_no_buck=Y`，则标记参数异常。缺少参数或读取失败时结果为未知。无需为了采集进行刷写或充电试验。

## 本地联编与回归

使用 Clang 19.1.7 复用同版本的 6.6.144-4k-g4628044c9dcb 内核配置、Image、vmlinux 和符号表，重编充电服务、过压监测两个树内模块，另在干净目录联编 160 个外部模块。核对全部 9,696 个外部构建输入，包括生成的 Kbuild。完成严格 modpost 和模块 BTF 生成，未在本地重编 Image。

- 485 个树内模块和 160 个外部模块共计 33,529 条版本化导入。与同一工具链的 R78 本地方案相比，22,193 个符号的提供方名称和 CRC 一致。逐个比对 ELF 可执行分节，仅 `goodix_core`、`mca_business_charger_comp` 和 `mca_vbat_ovp_monitor` 有差异。充电服务新增一个布尔参数导入，监测器新增 12 个导入。共同导入的 CRC 全部一致。
- 唯一新增的直接模块依赖是 `mca_vbat_ovp_monitor` 依赖 `mca_platform_fg_ic_ops`。电量计接口已经排在监测器之前。四套策略的普通分区清单、加载顺序以及两类 Recovery 的加载顺序与上轮一致。分别检查首阶段的选项和模块副本、后期的选项和依赖索引。
- 以原厂和本地新生成的 EROFS 镜像运行测试。模块 660 项、内核 83 项、设备树 26 项，共 769 项全部通过，无跳过。GCC 与 Clang 故障回放启用 ASan 和 UBSan，未启用 LeakSanitizer。主机模拟包括 GPIO 两沿失败、初始化前后中断、缺少 ESD 寄存器、延迟策略注册、模拟电量计读错和监测过程中关机。没有连接实际芯片。
- CI 设备树容器按选择表重新合成 32 份 DTB，逐份比对 SHA-256。新增检查验证充电服务与监测器同属一个父节点，电量计策略和监测器均选择单电量计，无线平台与无线充电策略未启用。原有供电和温控检查结果无变化。

| 装配配置 | 普通模块数 | 普通首阶段 | 基础 Recovery | 触控 Recovery | 加载顺序关系 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 通用 TFA | 357 | 116 | 214 | 217 | 1,027 |
| 通用 SIA | 358 | 116 | 214 | 217 | 1,028 |
| 澎湃扩展 TFA | 381 | 117 | 215 | 218 | 1,051 |
| 澎湃扩展 SIA | 382 | 117 | 215 | 218 | 1,052 |

每行的两个 Recovery 数字已包括普通首阶段。扩展模式只验证所选服务与连接模块的装配，不代表可直接在原厂澎湃系统中启动。

## 镜像和设备仓库复核

普通、基础 Recovery 和触控 Recovery 合计 12 组，均完成 boot、双片段 vendor_boot、选定 DTBO 和两份 EROFS DLKM 的离线装配与回读。验证 983 份 UAPI 头文件和对应的设备仓库转换补丁。各组设备端源码与同配置 R77 的转换结果逐文件相同，独立交接的模块及其参数另行校验。

每组解析 27 份 Android.bp，普通模式核查 51 条本地路径，两种 Recovery 各核查 52 条，未发现路径错误。四条 QCRIL 模块引用不在路径检查范围内。另行对照确认两个本地模块有声明，两个外部文件组的 10 份配置 SQL 和 16 份其它 SQL 均保留在提取清单。当前没有据此确认外部文件实际齐全，也没有执行数据库生成或完整 Android 构建。

## R78 的完整 Actions 构建复验

[ARM64 完整编译](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/53052354080)和[设备树检查](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750-modules/actions/runs/53052354086)均成功，核对 5 份归档的 SHA-256。内层 ARM64 归档的 SHA-256 为 `cd158751c3911368223c625dcbf2683257d3c8aee05bf8153c62b22107c2b80a`，与构建日志一致。逐项检查 694 个文件、7 个内核输入、485 个树内模块、160 个外部模块和 33,519 条版本化导入。

比较 R77 与 R78 两次 Actions 的模块 ELF 可执行分节，仅 Goodix 有变化，新增导入 `devm_regulator_put`。导出方名称、CRC 和直接依赖一致。内核 Image 的摘要不同。核对 vmlinux，66,239 条具名代码符号记录的名称、地址与长度相同。版本串中构建主机和时间有变化，.text、.init.text 和 .exit.text 的差异集中在地址相关指令的立即数。不能据此断定镜像逐字节相同或实机可互换。

CI 原生装配归档中 TFA 的 357 个和 SIA 的 358 个精简模块与同一批 R78 文件重新装配的结果逐个一致。两种原厂参考合计同名覆盖为 628/629，唯一未计入常规联编的 `mitee_dlkm` 继续单独验证。两组参考各匹配 187 个导入和 3 个导出。额外的 `__sw_hweight32` 由内核提供，临时模块已由 CI 删除。该结果不能证明服务或设备已经可用。

用冻结在 R78 的工具对该轮 Actions 产物重跑全部 12 组装配、镜像回读和设备仓库转换。与 R79 的 12 组结果相比，模块数量、正常及恢复模式的加载顺序、设备端源码、局部引用与显式 init 动作检查结果一致。两批使用不同工具链，充电及触控模块和 Recovery 选项必须按各自版本使用。
