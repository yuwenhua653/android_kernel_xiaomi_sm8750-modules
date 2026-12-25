# Annibale experimental services

All eight objects are **build-only**. The source verifier checks their concrete
imports and the 25 MIST exports. The normal boot and vendor plans reject them.
Do not install them manually. Matching names, checksums of shared symbols and
matching dependencies do not qualify an OEM interface or userspace policy.

## MiCode ports

* [ftun](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xiaomi-modules/mi_net/ftun)
  is the software File Tunnel ULP. Keep the kernel AEAD implementation, reject
  failed TCP ULP registration and unwind per-network and stream resources.
  Counters are now per network namespace. Failed creation and independent
  cleanup are exercised in the host fixture. No empty TCP diagnostics callbacks
  are registered. Userspace negotiation and transfers require a live peer.
* [tango32](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xring-modules/drivers/tango)
  provides the translator API including compat ioctl dispatch with the LSM
  check from the compat ioctl path, getdents, lseek, robust list and layout
  calls. Directory position serialization follows the target kernel. Default node mode is
  0600. There is no SELinux, ueventd or userspace integration in this change.
  The translator and its ABI version still need a real system test.

## Reduced implementations

| Name | Implemented | Not covered |
| --- | --- | --- |
| debug_ext | Aggregate system, swap and DMA-BUF counters on demand | Panic controls, per-task and reserved-memory attribution |
| lb | Read locality and mapping/readahead events for one explicitly selected UID | Device ABI, working set restoration, swap-in and pinning |
| node_cache | 128 compressed shadow slots for clean F2FS node pages. Lookup counts tags only. Reclaim compares sampled contents and failed removal invalidates the tag. | Persistent coherency, reuse across mounts, restoration and actual I/O savings |
| mist | PMU sampling, DDR residency deltas, frame wait correction and passive latency and bandwidth callbacks | Active votes, vendor timers and policy, instantaneous clock measurement, 19 other reference exports |
| miwill | Explicit two-port RTNL link, 0xeee1 redundancy frames, duplicate suppression and lower-device removal | OEM generic-netlink controls, gateway discovery, per-app accounting and AP interoperability |
| matt | Library for per-flow timestamp and delivery accounting, RTT, loss and bandwidth estimation | Socket, wire protocol, retransmission, crypto, userspace control and complete transport |

The sampler rejects zero or resetting DDR data, keeps rate estimates for at most
one second, and never treats DDR QoS as L3. A missing sample produces no
correction. The callback provider must unregister before its code is unloaded.
See [MiCode MIST](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/da9af1b6d83e1f53e4b8e4f4421e3c4161d2133d/drivers/mihw/mist)
for the public prototypes and GPU cycle units. The kernel here uses the
standard Qualcomm monitor paths without a MIST dependency.

The MiWiLL data path follows the frame layout in the
[GPL dash reference](https://github.com/Content-Creation-Club/android_kernel_device_modules_xiaomi_dash/tree/403b9da3dbb03e216b1cc8f4f4127e634e15bf04/drivers/misc/xiaomi/miwill).
It requires a valid gateway MAC as link data attribute 1. No interface is
created on insertion. Port membership goes through the standard master API.
There is no global netfilter collector, event thread or private mode module.
The independent [MATT estimator](observers/matt.c) uses the delivery rules
from [the GPL community port](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/matt).
It does not access private kernel symbols or register a tunnel.

MiTEE is verified separately in a disposable directory. Its binary is never
part of this directory or the release archive. Only the public revision,
source digest and comparison results are kept. The local probe also accepts
both pinned original reference ELFs for an independent check.
