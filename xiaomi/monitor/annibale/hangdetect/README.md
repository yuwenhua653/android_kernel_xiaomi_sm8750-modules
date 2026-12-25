# Annibale Monitor_Hang diagnostics

This GPL-2.0 port uses Xiaomi's [MiCode bixi-v-oss hangdetect source](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/56295df675b92553f83bbf333f88b0c6ee8fa7bc/drivers/xiaomi/hangdetect).
It keeps the Monitor_Hang misc device, five implemented ioctl numbers,
poll notifications, init stop/start writes, a 120-second boot grace period,
30-second heartbeat ticks and the optional monitorhang/enabled DT property.

HANG_KICK takes an immediate timeout in seconds. Zero disables monitoring.
A positive interval is rounded up to at least three ticks. The watchdog
notifies poll clients with two ticks remaining. The allowlist holds up
to 32 process-name prefixes. Root and Android system UID can kick and
maintain the list. Graphics UID can also use the SurfaceFlinger state
interface. SF writes retain the upstream thread-name checks. The init
write interface requires PID 1 and root.

At expiry the diagnostic port emits a rate-limited kernel warning and
disarms until the next kick. It deliberately omits forced crashes,
signalling other processes, process memory access, stack dumps, real-time
threads and minidump registration. Consequently it has no dependency on
minidump. Disabled monitors leave no periodic work queued. Pending work is cancelled synchronously on unload.

Check both target ROMs for heartbeat caller privileges, poll timing,
SurfaceFlinger state round trips and rearming after suspend. Use the
kernel's regular external module build against the complete target tree.
