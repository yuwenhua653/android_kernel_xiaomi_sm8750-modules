# Annibale scheduling experiments

All six modules are **build-only**. Do not package them under the stock module
names. They do not provide Xiaomi's private scheduling symbols or policy, do
not require MIST, and have no board, performance or thermal qualification.
The four AOSP scheduler names describe a coordinated new GPL implementation.
Only the three annibale-prefixed functions in annibale_sched.h form its API.

The public reference for the perflock names, UTC text format, scheduler
threshold convention and Binder transaction scope is MiCode/Xiaomi_Kernel_OpenSource
commit 56295df675b92553f83bbf333f88b0c6ee8fa7bc on bixi-v-oss, under
drivers/misc/perf_helper and drivers/staging/binder_prio. This implementation
uses the matching Android 6.6 hooks. It contains no vendor module data.

## Runtime model

Controls below live in the module's parameters directory unless specified.
They are owner-only. Initial values leave all trace hooks, votes and proc
services inactive.

- mi_schedule accounts sched_stat_runtime deltas by CPU for one Android UID
  in the initial namespace. Setting tracked_uid resets the counters and
  changes the generation. The default -1 removes the hook. package_runtime
  reports nanoseconds. Shared-UID packages cannot be separated.
- miloadtrace computes CPU load from consecutive snapshots. It rejects
  changed epochs, counter rollover and intervals outside 1 ms to 1 s. Per-CPU
  runtime is clamped to the window to account for delayed scheduler updates.
  Total load ranges from 0 to 8000 per mille. This is CPU time, not capacity.
- migt accepts explicit frame_end writes of 1. The first boundary sets a
  baseline. history_load records 16 intervals and any request status. A
  request requires frame_boost_enable, a missed deadline within three frame
  periods and sufficient peak CPU use. Initial targets are 60 fps and
  850 per mille. No Android frame producer is attached automatically.
- metis accepts a CPUFreq minimum vote only with mi_fboost_enable and an
  explicit nonzero floor_khz within the CPU's policy. Only one request is
  allowed per 100 ms. mi_boost_duration defaults to 8 ms and allows 1..50 ms.
  A delayed worker removes the vote. Actual expiry depends on workqueue
  latency. Setting either enable or floor to zero releases it synchronously.
  Changing the tracked UID prevents new requests from an old generation.
- binder_prio can collect aggregate counts with prio_debug. The separate
  fallback_nice control permits -4..-1 for a synchronous RT-origin request
  to a non-RT-inheriting node of the graphics or camera service. Caller UID,
  service UID and exact service comm must match. The default 0 preserves
  Binder behavior. The code never grants RT policy, changes node defaults
  or calls a scheduler setter.
- perf_helper requires services=1 at load to create six proc entries and
  /sys/module/perf_helper/sched_assi. Records and deduplicated exceptions
  are bounded to 2048 and 128 entries. PID lookup is read-only. The two
  scheduler thresholds are in milliseconds, with 60000 meaning disabled.
  Waiting-time samples depend on kernel schedstats being active. Running
  time counts completed dispatches by scheduler execution time.

This subset does not implement vendor task groups, proprietary frame and
WALT hooks, direct reclaim, memory-cgroup controls or affinity changes.
Host tests exercise the C callbacks with fault injection. They do not
exercise real Binder locks, CPUFreq policy lifetime or interrupt timing.
