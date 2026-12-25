# Annibale Xiaomi network modules

The three output names occur in the supplied HyperOS 4 and AOSP vendor_dlkm
load lists. Build these together with the 6.6.144 kernel that will load them.
The original reference modules use two different 6.6.57 releases. None of
their executable bytes, metadata or version records belong in this directory.

## Provenance

- Xiaomi [dijun-v-oss mi_net](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xiaomi-modules/mi_net)
  supplies the miicmpfilter sources and the original minet interface and flow
  format. The public MiCode minet does not have the OS4 traffic class commands.
- [Dada community port](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/minet)
  provides the minet extensions for generic netlink, TC and the Android
  IDLETIMER adaptation. Its core follows the above MiCode core.
- [Dada TCP model](https://github.com/klarnet2009/dada-closed-modules/blob/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/reconstructed/mibbr/tcp_mibbr.c)
  implements the additional BBR tuning on top of Linux TCP BBR. This uses
  the GPL option of the dual license. The model and the TC extensions are
  community reconstructions. Xiaomi has not confirmed them for Annibale.
  TCP registration, policy storage and socket selection are implemented
  here using normal kernel interfaces.

## Build and validation

Use an ARM64 Android kernel with INET, IPV6, NETFILTER, NF_CONNTRACK,
ANDROID_VENDOR_OEM_DATA, ANDROID_VENDOR_HOOKS, TRACEPOINTS, PM_SLEEP,
PROC_FS and SYSCTL. The Android TCP state tracepoint and exported Linux TCP
congestion-control, socket and minmax functions must be available to the
modules under the build's symbol policy. Use the normal external module
stage or run the following in a disposable source copy after a full kernel
build with a real Module.symvers.

```sh
make -C "$KERNEL_SRC" O="$KERNEL_OUT" ARCH=arm64 LLVM=1 M="$PWD" modules
```

The two original minet text sections matched, as did the two miicmpfilter
text sections. The mibbr text sections differed. Comparing the original
module pairs only, the shared import CRCs agreed for 60 minet records, 16
miicmpfilter records and 30 mibbr records. The HyperOS mibbr also imported
strncmp. Check newly built modules separately against the actual kernel
providers. A matching name or an object-only build cannot establish that a
ROM will load the result.

## Behavior and boundaries

- **miicmpfilter** handles icmp_unreach v1 OPEN and CLOSE. It reports
  outbound WLAN IPv4 ICMP unreachable messages quoting UDP to the events
  group. Header checks handle non-linear packets, short quotes, fragments
  and IPv4 options. It accepts traffic regardless of notification success.
- **minet** keeps minet_genl v1 and minet_event, per-UID flow summaries every
  five seconds and the traffic class list and tc_high idle notifications.
  The original OEM conntrack UID slot is used. A bounded aggregation table
  holds up to 128 UIDs and 128 distinct destinations per UID per interval.
  Additional new destinations are omitted until the next interval. The TC
  list is separate and holds up to 512 entries. Both netlink families limit
  commands and event subscriptions to administrators.
- **mibbr** registers the TCP algorithm without changing the system default.
  The root-owned /proc/mibbr/config accepts clear or a comma-separated list
  of up to 30 UIDs and requires CAP_NET_ADMIN for writes. The initial list
  is empty. A new active TCP connection for a selected UID is considered
  when it reaches ESTABLISHED. A bounded worker calls tcp_setsockopt after
  the handshake. A closed or orphaned socket, explicit algorithm choice,
  route lock or a full queue can leave the original algorithm in place.
  Clearing the policy affects future selections. This differs from the
  community module's outbound packet hook and live connection switching.
  The net/bbr sysctls include OS4 factors and the earlier bbr_rtt_factor.
  A nonzero legacy factor selects the older single-RTT calculation. Defaults
  follow OS4. There is no lookup of internal functions or manual change to
  the congestion ops pointer.

On each ROM verify module load and SELinux access, controlled netlink
subscriptions, WLAN idle/active transitions across suspend, and correct
TCP_CONGESTION on new IPv4 and IPv6 sockets for selected and unselected
UIDs. Check that clear leaves subsequent sockets on the system default.
Runtime behavior and userspace permissions need device validation.
