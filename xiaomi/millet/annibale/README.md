# Annibale Millet for Android 6.6.144

Build all seven modules together. The shared vendor ramdisk loads six.
Keep millet_oem_cgroup separate until its legacy freezer policy has
been tested on both ROMs. The unload protocol between the two Binder
modules requires both rebuilt modules.

## Sources and ABI

- Xiaomi [MiCode dijun-v-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/0b426219a9a24b56c1593ebc84edb8a3f3b897b0/xring-modules/drivers/mihw/millet)
  supplies the original Millet UAPI, module interfaces, Binder notification
  model, signal and packet filters, handshake and legacy freezer policy.
  The original millet_core.c is split into core.c and uid.c here.
- [Community OS3/OS4 interface notes](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported)
  helped identify UID commands, the Binder status protocol and public
  function signatures. No alternate genksyms declarations, CRC overrides,
  copied private Binder structures or binary objects are required.
- [Annibale kernel](https://github.com/yuwenhua653/android_kernel_xiaomi_sm8750/tree/8ac58e69b400524a5cfa0cdaa16670e32573e1a0)
  provides the actual Binder headers, locking and tracepoint prototypes.
  The OS4 and AOSP reference modules both use Netlink protocol 31.
  The 64-bit command and event payloads are 80 and 144 bytes respectively.
  Kernel pointer slots and reserved padding in event messages stay zero.

The core exposes the legacy 74-entry core_uid_rec array and the newer UID
set API. The array remains live storage with an overflow hash table.
Each hash table has a 1024-entry limit. Packet notifications consume a UID
once across CPUs. Command 3 clears packet UIDs, leaving the core policy
unchanged as on OS4. Command 100 with value 111 enables Binder filtering
after an acknowledgement to the package listener. Command 101 with the
same value disables it. Netlink requests are restricted to UID 0 or 1000.
Closing a registered Binder or package port disables the filter.

## Build

Use the parent kernel's normal external module build with its complete
configured output directory. The Makefile selects the legacy controller
module only when CONFIG_CGROUP_FREEZER=y. The target also uses 64-bit
ARM, modules, procfs, cgroups, IPv4, IPv6, Netfilter, Android Binder and
Android vendor hooks. A full modpost and matching vmlinux are needed for
ordinary module versioning and BTF.

## Integration and validation

- Load millet_core first, then millet_pkg, millet_hs, millet_sig and
  binder_gki. Load millet_binder after both binder_gki and millet_pkg.
  The legacy freezer module has no Millet module dependency.
- Keep the in-tree Binder source and headers synchronized. The transaction
  hook runs after the Binder security check at buffer allocation. Failed
  allocations consequently do not produce transaction notifications.
  The synchronous thaw path uses the target reference held by Binder
  and the target's inner lock. It skips outstanding transactions and
  active freeze waiters. No Binder userspace payload is inspected.
- The legacy freezer policy applies only to migrations through the v1
  freezer controller. It permits self migration, Android system UID
  and CAP_SYS_ADMIN. Both registration and removal use cgroup_mutex,
  which covers can_attach calls on this kernel. Existing callbacks are
  left intact and cause registration to return EBUSY.
- Test on both ROMs with complete, versioned modules. Check loopback,
  SIG handshake, listener restart, IPv4/IPv6 one-shot notifications,
  Binder idle/busy queries, allowed and blocked sync and oneway calls,
  freeze/thaw notifications and legacy freezer attach permissions.
  Repeat module removal and insertion in reverse dependency order
  under concurrent traffic on a test build. Check for lockdep, CFI,
  lost notifications and stale listener state.
