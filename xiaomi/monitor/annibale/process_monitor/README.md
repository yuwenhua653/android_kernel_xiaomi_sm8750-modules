# Annibale process monitor

Adapted for Linux 6.6.144 from the GPL-2.0 [community reconstruction for
dada](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/reconstructed/process_monitor).
The proc names, signal table, history format, D-task list syntax and
Netlink protocol follow that reference. This is a diagnostic port. It
does not claim Xiaomi source provenance or binary equivalence.

The module uses the standard Android signal and hung-task trace hooks.
Enable CONFIG_ANDROID_VENDOR_HOOKS, CONFIG_DETECT_HUNG_TASK, CONFIG_NET
and CONFIG_PROC_FS. The scanner runs at the native watchdog cadence.
It reads the scheduler counters and leaves the native watchdog policy
and timeout decisions unchanged.

Under /proc/process_monitor, the Android system group and root can read
signal_record/history and D_task/get_log, configure signals with
signal_record/monitor_list and manage D_task/detect_list and
D_task/ignore_list. Detection uses up to 20 process or thread prefixes,
with per-rule timeouts in seconds from 1 to 120. Writes replace a list
unless the first line is addition or clean. Changes apply only after
the entire input validates. All fields must fit TASK_COMM_LEN including
the terminating NUL. A privileged listener registers with Netlink 23,
flags 0x4449. Port IDs come from the sending socket. Reports are bounded
to 4096 bytes.

The diagnostic implementation omits the debug_into_D fault injection
entry, forced crashes, stack dumps and reading memory from other tasks.
The sysctl settings remain under native kernel control. Hardware tests
should cover both ROMs, signal history wrap, invalid list rejection,
listener restart, hung-task notification and module reload.
