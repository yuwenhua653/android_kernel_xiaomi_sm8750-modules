# Redmi K90 annibale 内存模块

目标为本仓库配套的 SM8750 Android 15 6.6.144 ARM64、4 KiB、单节点配置。用外部模块 Kbuild 编译，启用内核已有的 Android vendor hooks、cpuset、procfs 和 sysfs。三个模块都无需其他小米模块提供符号。保留原始作者和许可证标记。构建时只从目标内核生成符号版本。

## 来源和适配范围

* [MiCode bixi-v-oss 的 unfairmem.c](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/56295df675b92553f83bbf333f88b0c6ee8fa7bc/drivers/staging/mi_mem_engine/unfairmem.c) 提供场景接口和水位调节逻辑。适配版按本机的六个 PID 槽接收五个场景 TID 及 SurfaceFlinger，使用 PID 引用防止数字复用，按序列锁提交完整配置。新增本机的 shrink_slab_bypass 钩子，只对选中的启动线程跳过部分 slab 回收，保留最后一级回收。适配 /proc/mi_mem_engine/scene_tid 和 sf_pid。
* [MiCode bixi-v-oss 的 mi_mempool](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/56295df675b92553f83bbf333f88b0c6ee8fa7bc/drivers/staging/mi-perf/mi_mempool) 提供预留池、按进程限制及内存压力判断的基础方案。本机版重写池管理和生命周期，按两份参考模块的阶数 0、1、4、5 分配，容量上限分别为 64、1、1、1 MiB。补充采用延迟工作和非回收分配，释放钩子只提供进度信号。使用目标内核的 prep_compound_page。拒绝 DMA、显式清零标签以及启用硬件 KASAN 时要求跳过标记的请求。/sys/kernel/mi_mempool 下有 general_stat_info、process_use_count、config、pids、direct_reclaim_threshold_mb。pids 接受正 TGID 加入、负 TGID 移除、0 清空。阈值按“编号 MiB”写入，编号 1 可写 -1 恢复自动阈值。
* [MiCode dijun-v-oss 的 dynamic_readahead.c](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xiaomi-modules/mi_dynamic_readahead/dynamic_readahead.c) 提供水位及预读窗口策略。采用其 cpuset 背景组方案，保留实时任务预读，无 XRING QoS 依赖。根据本机公开参数接口补充 EROFS 大页预读开关和 fault_around 应用位图，按 Android 用户空间分隔识别 10000 至 10511 的应用 ID，写 0 清空。AOSP 对照的早期加载表没有请求该模块。

## 验证边界

本机参照为澎湃 4 OS4.0.6.0.XPKCNXM 及 [annibale AOSP 对照](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/tree/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules)。核验同名模块、厂商钩子、参数及控制节点。实际线程筛选、补充时机、统计输出、阈值和应用名单可能与两个系统版本不同。上线前还需两套 ROM 的真机启动、内存压力、并发读写参数、卸载重载、OOM 和 EROFS 场景验证。优先与现有内存分配钩子共同检查，已由其他钩子提供的页会保持不变。

可独立运行下列主机策略测试，覆盖多用户应用索引、偏移下溢、阈值写入边界和保留页数。测试和内核模块共用 memory_policy.h。

```sh
cc -std=c11 -Wall -Wextra -Werror tests/memory_policy_test.c -o /tmp/annibale-memory-test
/tmp/annibale-memory-test
```
