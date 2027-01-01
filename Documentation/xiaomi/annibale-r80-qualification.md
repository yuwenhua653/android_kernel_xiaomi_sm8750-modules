# Redmi K90 标准版 6.6.144 R80 联编与主泵识别

适用于 annibale。包含 [R79 的有线充电监测和 Recovery 触控修复](annibale-r79-qualification.md)。本轮内核锁定为 [7930cc52](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/commit/7930cc52d7f8396b42f526617f597410412feaab)，设备树仍为 d1f0ef4d。产物用于离线核验，未做真机开机、可信服务和充电测试。

## 主泵

普通系统加载本版驱动后，可以读取探测阶段缓存的主泵型号。

```sh
adb shell cat /sys/bus/i2c/drivers/sc8581_charger_pump/master_model
```

只采信显式主泵节点的既有 ID 读数。读取属性不发起 I²C 访问。0x85 报告 SC8585，0x46 报告 SY6541。后一种情况下驱动在 SC 初始化前返回 -ENODEV，保留识别结果，避免套用 SC 保护配置。SY6541 的充电控制仍需独立适配。两个型号共用设备树匹配项，不能据此判断某台手机的型号。

未采到有效型号、读取失败和证据冲突分别返回 unknown、read_error 和 conflicting。驱动卸载后该属性消失。详见[内核说明](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/blob/7930cc52d7f8396b42f526617f597410412feaab/Documentation/xiaomi/annibale-pump-identity.md)。

`tools/capture_annibale_boot_readiness.py` 将型号和状态写入 `assessment.driver_bindings` 的 `pump_model` 和 `pump_model_status`，始终保留 `charging_qualified=false`。如已有同一台手机单次启动的内核日志，可在本地执行 `python3 tools/annibale_pump_identity.py < saved-kernel-log.txt`，无法确认时返回非零。无需试充或上传日志。

## MiTEE

完整 ARM64 工作流从 [GPLv2 上游固定提交](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/mitee_dlkm) 取源码。`--mitee-source` 只接受通过文件集摘要检查的普通 C 和头文件，使用本仓生成的 Kbuild 和同批模块进行严格 MODPOST。原厂参考摘要只用于事后对比。

- `mitee-abi.json` 从真实联编 ELF 核对文件摘要、vermagic、5 个依赖、3 个导出和 187 对导入符号及其 CRC。允许编译器额外引入已由本次内核验证的 `__sw_hweight32`。
- `source-coverage.json` 必须覆盖两套参考清单，且同名集合必须包含 `mitee_dlkm`。只运行独立探针无法满足这一条件。
- 这份上游实现仍不完整。`xiaomi/mitee/annibale/mitee_dlkm.ko` 只保留在编译产物中，列入 `BUILD_ONLY`，不加入普通、Recovery 或关机充电启动清单。联编结果不能证明可信应用或固件交互正常，请勿在真机加载该模块。

旧版普通策略即使没有 `oss_profile`，也会检查依赖展开后的模块归属和内建列表。导入已有计划、生成 Recovery 副本、生成 ROM 的 Make 配置时再次拒绝 MiTEE。另行传入的两类关机充电加载变量同样不得请求该模块。以上检查同时覆盖连字符和下划线写法。
