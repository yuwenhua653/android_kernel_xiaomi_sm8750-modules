# Annibale power and frame services

The AOSP reference and HyperOS 4.0.6 load xm_power during first stage.
Both list powersave and unionpower under vendor_dlkm. All three are
standalone GPL modules. This build requires 64-bit ARM, eight CPUs,
CPUFreq and PM sleep support.

## xm_power

The [Xiaomi power detector interface](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/xm_power)
has reset, task_print_period and wakelock_print_period under /sys/xm_power.
The defaults are 20 and 10 seconds respectively for the two periods.
Zero pauses an individual sampler. Writing reset restores the defaults.
The port uses the kernel's task_cputime_adjusted and wakeup source APIs.
Deferrable work, bounded history and PID start times limit the overhead
and prevent attributing stale CPU time to a new task with the same PID.
At most 8192 live thread histories and 16 active wake sources are reported
or considered per pass. Sample intervals can stretch while CPUs are idle.

## powersave

The [MiCode bixi-v-oss power saver](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/56295df675b92553f83bbf333f88b0c6ee8fa7bc/drivers/mihw/powersave)
defines /sys/powersave/limit_buf and /sys/powersave/boost. Rates select
an index in the descending table of frequencies for a CPU policy.
Shared domains use the strongest requested cap. The module only adds
FREQ_QOS_MAX requests after a valid list is written. A rate of 100 or a
boost releases this module's limit. Existing thermal constraints continue
to apply. Values outside 0 through 100, malformed strings, duplicate CPUs
and oversized inputs are rejected before changing the configuration.
A policy removal drops its request. Reapply limits after driver reprobe.

## unionpower

The [MiCode bixi-v-oss frame monitor](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/56295df675b92553f83bbf333f88b0c6ee8fa7bc/drivers/mihw/unionpower)
defines the two 48-byte ioctls on /proc/unionpower/ioctl and the six
module parameters. FRAME_MONITOR_ENABLE defaults to zero. The caller's
process leader sends VSYNC and its RenderThread submits queue events.
A bounded window tracks up to five frames per process for 32 processes.
The read-only /sys/unionpower/frame_jank endpoint supports notification
and expiry. Timing heuristics, cross-thread call patterns and permissions
still require traces on both ROMs. No GPU or CPU boost is issued here.
