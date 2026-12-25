# Annibale 澎湃 4 调度与内存候选

本目录为 SM8750 4 KiB 内核的九个独立 GPL-2.0-only 模块。现阶段只编译和离线测试，不加入 AOSP 或澎湃系统的自动加载清单，不与原厂同名模块或单个原厂调用方混装。`mi_reclaim` 与 AOSP 候选 `mi_perf_memory` 会争用同一个 sysfs 目录。当前实现没有完成原厂 ABI 替换或真机功能验证。

## 接口依据

- [MiCode 公开 XRing 源码](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xring-modules) 中的 `include/soc/xring/perf_actuator.h`、`drivers/cpu_sched/qis` 和 `drivers/cpu_sched/walt` 提供接口参考。XRing 平台与 SM8750 的内核扩展不同。
- [社区公开实现](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported) 用于核对设备名、结构布局、命令编号及参数。另对照 Annibale 原厂模块的依赖、参数和符号名。这里独立实现控制路径与状态管理，只依赖同批源码及目标内核提供的接口。模块版本由 Kbuild 生成。
- 不读写外部驱动私有结构、OEM 任务槽位或硬编码地址。所有调度、工作队列和回收策略默认关闭。即使开关关闭，加载仍会注册节点、跟踪点和清理回调，开销待实测。

## 模块行为与边界

| 模块 | 已实现 | 重要边界 |
| --- | --- | --- |
| `perf_actuator` | `/dev/xr_perf_actuator` 与 `/dev/xr_fbt`，0600 和 `CAP_SYS_NICE`，完整命令匹配、注册冲突检查、注销等待 | 只处理下列已登记命令，其余返回 `ENOTTY` |
| `plat_common` | 256 项共享任务表，按任务对象生命周期清理，成批更新先校验再提交 | 私有分组不写入 WALT。表满返回 `ENOSPC` |
| `rtg` | 单任务与最多 15 个任务的分组提交、32 位 CPU 偏好、利用率、整组清除 | 组 1 至 19，0 表示退出。偏好供同批模块消费，不强制迁核 |
| `vip_sched` | 0 至 10 的基础与临时优先级，查询、继承及恢复 | 0 取消，数值较大者优先。不直接重排 CFS 队列 |
| `xr_qi` | 任务等级读写、进程内最高等级查询、设置通知、最多 128 个同步 Binder 事务的嵌套继承及撤销 | 满时跳过新增继承。只传播高等级和 VIP 标记，不实现异步 Binder 及锁等待继承 |
| `xr_qs` | 结合 QoS、VIP、组偏好与游戏窗口设置 schedutil 频率提示，限制为参考值的 768/1024 以内 | 只对调用该钩子的本地策略生效，不修改调度类别、RT 优先级或 CPU 亲和性 |
| `mi_game` | 统计目标组内 VIP 线程的 CPU 运行时间，按帧率折算负载并发布有时限的组提示 | 默认组 13。统计窗口不同于屏幕呈现时间，尚未接入 MIST、GPU、围栏和 WALT 专有接口 |
| `mi_wq_dynamic_priority` | 为高 QoS 的即时块 I/O 选择允许范围内的高容量 CPU | 沿用内核高优先级 kblockd 工作池，保留延迟、已处理和非任务上下文的原路径。没有提升工作线程为 FIFO |
| `mi_reclaim` | 高 QoS 用户任务直接回收无进展时，异步请求所属非根 memcg 主动回收，支持 `refill_cpus` | 每秒至多一次，每次请求一个 `SWAP_CLUSTER_MAX`，不主动请求交换。实际回收量与耗时由内核决定。没有全局回收、预留池或跳过节流 |

## 控制约定

- `xr_perf_actuator` 类型为 `'x'`。写命令 2 传 `{s32 tid, s32 group}`，3 和 4 传 `{s32 group, u32 mask_or_util}`，7 传 `u32 group`，0x1e 传 `{s32 tid, u32 vip}`，0x25 传 `{s32 group, u32 nr, s32 tid[15]}`。组利用率上限为 1024。
- `xr_fbt` 使用相同类型，写命令 7、读写命令 8 和 9 均传 `{u32 value, s32 id}`。分别设置线程、查询进程和查询线程。等级接受 0 至 10，可带 0x20 标志。等级 6 归为第二档，超过 6 归为第一档。设置显式标签与启用 Binder 继承相互独立。
- `/sys/kernel/qos_inherit/inherit_enable` 与 `/sys/kernel/qos_sched/sched_enable` 接受 0 或 1，分别对应 `xr_qi.binder_inherit` 和 `xr_qs.enabled`。写入这两个 sysfs 节点还需要 `CAP_SYS_NICE`。关闭继承会清空未完成事务。
- `mi_game.flt_target_fps` 为 1 至 240 时采样。`frame_boost_enable=1` 且组负载达到 640/1024 才申请一个窗口的提示，由已启用的 `xr_qs` 消费。`mi_set_flt_target_delta` 的单位按 10 微秒处理，最大 100 毫秒。
- `/proc/mikblockd_enable` 需要 `CAP_SYS_NICE`。`/sys/kernel/mi_reclaim/info` 需要 `CAP_SYS_RESOURCE`，只支持 `enable 0` 和 `enable 2`。回收开关也可由 `mi_reclaim.enabled` 控制。`refill_cpus` 接受有效非空 CPU 列表。其他厂商位和调参文件尚未实现。

## 离线验证

在模块仓库根目录运行 `python3 -B tools/tests/test_annibale_os4_sched.py`。再次运行时加上 `ANNIBALE_HOST_SANITIZE=1 ASAN_OPTIONS=detect_leaks=0` 启用地址和未定义行为检查。夹具直接包含九份驱动源码，用宿主接口模拟注册、任务、CPU、时间及内存组。覆盖命令大小与方向、权限、初始化失败、资源耗尽、引用释放、嵌套继承、提示过期、I/O 约束、回收限速和卸载清理。

并发、RCU 宽限期、SELinux、用户态协议、机型实际调频器、内存压力响应、功耗和帧时间仍需设备测试。
