# Annibale power statistics

## Source and scope

[MiCode muyu-v-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/681e88870888dec258dd48b0ab8c908b303eb159/drivers/misc/mi-power)
documents the power mode getter, class attributes and sleep snapshot fields.
The [Dada public compatibility notes](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/mi_power)
describe LLC formatting, class order and the separate final CX vote.
This GPL-2.0-only driver uses Annibale's own QCOM_STATS supplier and normal
kernel module dependencies. It requires an ARM64 kernel with QCOM_STATS,
PM sleep support and wakeup source enumeration.

Build mi_power and qcom_stats together. Both target ROM inventories put
mi_power in vendor_boot. The public mi_power_mode() getter returns the
selector set via /sys/class/power_debug/power_mode, initially zero.
It has no direct CPU or charging policy effect. The temperature hint
accepts 0 through 9, with 10 indicating an unset value. Debug suspend
accepts 0 or 1. It starts disabled and enables one elapsed-time log
per suspend cycle. The wakeup list contains active sources only.

The mi_power_device/qcom_sleep_stats group exposes 10 read-only records.
The aggregate also includes WPSS, GPU and display if available. CX and DDR
vote files query the existing QMP telemetry interfaces only when read.
SMEM access uses a length-checked copy on each read. No worker polls the
supplier. Missing records may be absent from the aggregate, with individual
attribute reads returning errors. PMIC register writes, RAM dump controls,
battery-level remapping and private pointer callbacks are intentionally
unsupported. OEM modules requiring those callbacks cannot be mixed with
this implementation. Permissions, suspend/resume data and userspace parsing
remain subject to validation on both ROMs.

## Build and tests

The kernel changes consist of qcom-stats.patch, the two files under
kernel/scripts/xiaomi/tests and then provider-guards.patch. The final
provider and matching tests are also in guards. The module tree contains
the driver and its host tests. Add mi_power.o to xiaomi/power/annibale
and place mi_power in the early service group with a qcom_stats dependency.

Run the host tests after integration from the corresponding checkout.

```sh
python3 -B scripts/xiaomi/tests/test_annibale_stats.py
MI_POWER_TEST_ASAN=1 python3 -B tools/tests/test_annibale_mi_power.py
```

The provider harness exercises production routes, copy-out, vote and
removal code against virtual SMEM, MMIO and QMP endpoints. It checks all
13 sleep ioctl selectors against independent PID and item expectations,
the separate DDR frequency query, stale handles, short buffers, timestamp
overflow, 28/29-vote callers, LLC first reads, DDR mode bounds and
concurrent unbind. The module harness injects errors into 11 registration
steps and verifies cleanup, callback outputs, size limits, malformed input
and PM reporting. These are synthetic host tests. They do not exercise
physical firmware, on-device module loading or suspend current.
