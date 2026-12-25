# Annibale HyperOS network scoring

This optional GPLv2 module is for the HyperOS 4 vendor_dlkm plan. The
reference AOSP load list and module directory do not include miscore.
Its public starting point is the [Dada community reconstruction](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/miscore).
The Annibale implementation uses the same network_para_st wire layout and
counter semantics, with new packet readers and control lifecycle handling.

Build as an external module for Android 6.6.144 with INET, IPV6, NETFILTER,
ANDROID_VENDOR_HOOKS, TRACEPOINTS and SYSCTL. Use the target kernel's actual
exported providers, Module.symvers and normal build signing policy.

- nl_miscore version 1 accepts CAP_NET_ADMIN commands with command number 1.
  Attributes 1 through 4 respectively set enable, foreground UIDs, interface
  membership and reporting period. Up to four apps and four interfaces are
  tracked. The period defaults to 1000 ms and accepts 10 through 60000 ms.
- The last valid sender receives unicast command 2, attribute 5, containing a
  32-bit count and one 96-byte record per active link. The port comes from
  netlink credentials. Socket closure clears client state. Removing an
  interface also removes its link counters.
- net/miscore/miscore_enable and net/miscore/miscore_debug are root-only.
  Loading starts with accounting disabled and no packet callbacks attached.
  Enabling installs passive IPv4/IPv6 netfilter observers and the two Android
  UDP unicast receive callbacks. The observers always return NF_ACCEPT.
  No socket pointer, routing, packet data, congestion policy or mark is changed.
- Unlike the reference, inbound UDP uses the socket selected by the stack.
  This avoids running a second lookup and excludes non-unicast traffic.
  TCP estimates use header bounds checks, read-only socket snapshots and
  a 64-bit RTT accumulator. Brief races during TCP state transitions can
  affect classification. No UID or address is logged.

Validate control access, interface churn, foreground/background counts,
report intervals, socket close and repeated enable/disable on a test device
before relying on the scores. Host and ARM64 object tests do not establish
module loading or equivalence to stock.
