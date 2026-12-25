# Annibale AOSP 内存压力与手动回收候选

仅供 4 KiB 内核编译和离线验证。AOSP 参考版本的 `vendor_dlkm/modules.load` 第 195 行请求 `mi_perf_memory`。澎湃 4 的同一位置为 `mi_mempool`，后续 `mi_reclaim` 也会占用同名 sysfs 目录。禁止把本候选与后者同时装入。当前未加入任一系统的自动加载清单。

接口名、格式和默认阈值参考 [klarnet2009 的公开 GPL-2.0 社区重建](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/reconstructed/mi_perf_memory)，并对照 [Annibale AOSP 参考文件](https://github.com/xiaomi-annibale/android_device_xiaomi_annibale-kernel/blob/df318c6b1c81e17d4fdc0fc9333c00c4d90e928a/modules/vendor_dlkm/mi_perf_memory.ko)。此处使用 GPL-2.0-only 的独立实现。目标机实际行为待验证。

## 控制和限制

两个功能默认关闭。六个 sysfs 属性权限为 0600，写入额外检查 `CAP_SYS_ADMIN`。参数限十进制正整数字段或开关值 0，拒绝负数、溢出、多余字段和嵌入的 NUL。

- `/sys/kernel/low_free/low_free_enable` 取 0 或 1。开启后只在直接回收准备节流、空闲页低于阈值时向 `/proc/lowmemorykiller` 发布合并的压力通知。该文件仅 root 可读，支持 poll 和从偏移 0 读取。重复读取需重新定位到 0。打开的文件引用会阻止模块提前卸载。
- `low_free_parm` 依次为本候选采用的空闲水位、通知间隔、手动请求间隔。初值为 200 MiB、100 ms、100 ms。水位可设为 1 至 4096 MiB，间隔可设为 100 至 60000 ms。沿用 `interval_kill_time` 字段名表示通知间隔。没有杀进程动作，杀进程计数始终为 0。
- `/sys/kernel/mi_reclaim/greclaim_enable` 仅接受 0 和 2，后者允许显式触发一次回收。三个 Android 扩展钩子只统计压力、扫描及 slab 事件，保留原有扫描方向、节流和 slab 决定。没有任务名特例。
- `greclaim_parm` 的四个值为文件页下限、上限和匿名页下限、上限，单位为页。每组下限至少 1024 页、低于上限，上限不超过物理总页数。每批检查文件页是否超过上限。匿名页少于下限时保留文件页上限。匿名页高于上限时仅允许显式文件回收请求。
- `event` 沿用按 MiB 表示目标量及低位模式的约定。范围 10 至 32，位 0 表示显式请求文件回收，位 1 的强制匿名扫描返回 `-EOPNOTSUPP`。每次最多向内核根内存组发出 8 批各不超过 4 MiB 的主动回收请求，不主动请求交换。批次之间检查信号、中断、低收益和 100 ms 时间预算。内核单次回收的实际耗时与回收量可能超过请求值。无进展返回 `-EAGAIN`，部分进展记入累计页数。
- `madvise_interrupt` 为 0 或 1，在本候选中只控制本模块两批回收间的停止检查。系统 madvise 路径保持原样。

## 离线验证

在模块仓库根目录执行 `python3 -B tools/tests/test_annibale_mi_perf_memory.py`。测试用主机模拟接口执行驱动本身的初始化失败回滚、卸载、权限、输入边界、事件合并和回收预算逻辑。仍需在真机验证 SELinux 授权、通知消费者、内存压力、回收延迟和卡顿情况。
