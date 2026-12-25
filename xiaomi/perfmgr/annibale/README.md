# annibale perfmgr 候选

基于小米公开的 [warsaw-w-oss 的 perfmgr](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/8a58b40360496c110c198d4f8b51a50edb3a3ccf/drivers/mihw/perfmgr)，GPL v2。参照 [annibale-w-oss 的 DCVS 驱动](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/f66f8c8bcbe38044fab61d44ea7f7c224f82b3ea/drivers/soc/qcom/dcvs/dcvs.c) 检查投票机制。目标为 Redmi K90 的 4 KiB ARM64 内核。编译需要 CONFIG_QCOM_DCVS 及可用的 CPU 调频和设备树支持。

默认关闭帧策略、DDR、L3、GPU 策略。保留上游 CPU 策略数组和 DDR、L3 映射数值，映射只读。驱动不修改硬件频率表。通过 perfmgr_enable 启用后，perf_ioctl 的 40 字节消息由内核复制并检查，最多保留八路输入。帧间隔采用五帧窗口，调度改为串行处理和有界超时，行为仍需真机对照。控制文件仅允许所有者及其组使用，读取方式打开的描述符还需 CAP_SYS_NICE 才可提交控制命令。

每个 CPU 策略持有独立的频率 QoS 请求，关闭或超时后撤回自己的限制。每个已注册的总线通道使用 qcom-dcvs 的慢速投票接口，以独立名称提交带宽请求。先投零触发供应方重新聚合，随后注销。设备树没有提供 L3 slow path 时拒绝打开该通道。卸载前阻止新事件，移除 proc 和 sysfs 入口，同步取消延迟工作，再释放 CPU、PID 和投票引用。状态可从 /sys/devices/system/cpu/perfmgr_policy/state 读取。

两套参考模块均声明 69 个参数，其中有 67 个带类型。d_table、l3freq_remap_table、get_df_success 和 target_gpu_freq 在候选版中只读。保留 KGSL 的三个公开符号，使用调用期间复制的频率列表。GPU 反馈只允许降低已有目标，超时后交回原策略，不保留 devfreq 指针，不写入用户的 QoS 请求。当前配套源码 KGSL 未接入这三个接口。未确认外部通知函数的调用和卸载契约，因此不主动调用外部函数指针，设备端还无法验证 GPU 回调链。

主机测试覆盖频率等级边界、保护性限幅及 DCVS 映射。还需在两套系统检查应用启动、帧提示、CPU 热插拔、温控并发、禁用与卸载后的投票恢复。

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all tests/perf_policy_test.c -o /tmp/perfmgr-policy
/tmp/perfmgr-policy
```
