# Annibale aggregate I/O monitor

This original GPL-2.0-only implementation targets the SM8750 6.6 kernel.
The two Annibale references list `io_monitor` in vendor_boot. Both use the
same five boolean parameters and 14 tracepoint providers. The module uses
the typed Linux callbacks in `include/trace/events/{block,f2fs}.h` and
`include/trace/hooks/{mm,ufshcd}.h` and checks the request lifecycle
against `block/blk-mq.c`, `fs/f2fs/{file,gc,checkpoint}.c`, `mm/filemap.c`
and `drivers/ufs/core/ufshcd.c`.

Control and node names were cross-checked against the
[public Dash interface](https://github.com/Content-Creation-Club/android_kernel_device_modules_xiaomi_dash/tree/403b9da3dbb03e216b1cc8f4f4127e634e15bf04/drivers/misc/xiaomi/io_monitor).
That project describes its code as a reconstruction. No implementation,
binary data or recovered logs from it are included here.

## Scope

Qualification only. Monitoring starts disabled. The root-only
`/proc/io_monitor/enable` switch registers probes on demand and releases
them on disable. A failed attachment rolls back the probes already
registered. `reset_stat` accepts 1 to clear counters and invalidate pending
timers. The groups are `block`, `f2fs`, `ufs` and `iostat`. Thresholds
are in milliseconds, and zero disables the corresponding slow-event count.
Both proc statistics and the read-only `/dev/io_monitor` return aggregate
text with a header. The monitor has no fault injection, process list,
per-file records, raw address export or asynchronous event stream.

Block timing covers dispatch to final completion. Partial completions
contribute bytes as they arrive. Timers use 512 four-way buckets and
account for evictions, missing starts and backwards time under `dropped`.
F2FS reads account for requested bytes and page ranges. They do not
measure physical media traffic. UFS timing uses the HBA's issue and
completion stamps. SCSI status is assigned after the monitored completion
hook, so UFS rows do not report command failures.

This limited aggregate protocol does not implement the proprietary log
format, notification protocol or per-task analytics. Keep the candidate
outside normal boot pending a review of readers, permissions, overhead
and suspend behavior on both ROMs.
