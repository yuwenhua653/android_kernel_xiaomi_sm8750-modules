# Annibale Binder asynchronous pressure monitor

This original GPL-2.0-only diagnostic module is for build qualification.
The HyperOS reference identifies a Binder asynchronous buffer monitor,
a transaction-finish hook and the `mi_bindermeminfo` proc name. Its module
metadata declares no parameters or module dependencies. The implementation
here defines a new aggregate protocol. It does not reproduce proprietary
event records or guarantee compatibility with a stock reader. Keep it out
of boot and replacement lists for both ROMs.

## Sampling

The matching Android 6.6 tree supplies the hook declaration in
`include/trace/hooks/binder.h` and call site in
`drivers/android/binder.c`. The final argument is true for synchronous
calls. Only asynchronous deliveries to a Binder destination opened with
effective UID 1000 whose leader currently has the exact system server
name are eligible. These are diagnostic filters, never access checks.

At that point the Binder node and inner proc locks are held. The proc
retains both the leader and opening credentials. Each additional lock
is attempted once and released before the next. The probe never walks
a buffer tree, retains a task or transaction, allocates memory, changes
delivery or scheduling, or emits a log. It uses the matching
`binder_internal.h` and `binder_alloc.h` structures. A matching hook
symbol CRC alone cannot validate their layout on another kernel.

The low threshold follows `debug_low_async_space_locked()` in
`drivers/android/binder_alloc.c`. Free asynchronous space must be
strictly below one tenth of the total mapping. This reports the latest
sampled state. Buffer frees alone do not produce a recovery event.
A low sample does not identify a sender or establish spam.

## Controls and output

Monitoring starts off with no registered probe. The root-only proc node
`/proc/mi_bindermeminfo` accepts only 1 (enable) or 0 (disable) with an
optional newline. Writes also require `CAP_SYS_ADMIN`. Counters accumulate
until unload. Disable clears the latest low flag and drains the probe
and queued notifications.

The text snapshot reports `enabled`, `async_samples`, `pending_samples`
(already pending at the destination node), `low_samples`, `low_entries`
(transitions into low space), `last_low` and `skipped`. Skips include
UID-matched candidates whose leader could not be checked, contention
and inconsistent allocator samples. No identities, message contents
or addresses are returned.

Read an initial snapshot, then poll the same descriptor for readable
events and seek to offset zero before refreshing. Each open has its
own cursor. Generating a snapshot acknowledges the latest generation.
State changes and successful control transitions signal readers.
Notifications can coalesce. Probe notifications use IRQ work so the
probe does not directly handle waiters under Binder locks.

Each open pins the module for the lifetime of its poll registration.
The VFS drops epoll registrations before file release. Close descriptors
before unloading. Removal first closes proc access, then unregisters the
probe, waits for tracepoint users and finally drains IRQ work.
Host tests inject failures and simulate an in-flight probe during
teardown. Device validation is still needed for lock contention, suspend,
SELinux, userspace parsing and notification behavior.
