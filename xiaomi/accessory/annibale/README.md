# Annibale MCA PWM accessory review

**Compile-only external source. Do not put this candidate in a device image,
a module load list or a device tree.** No physical fan, pin assignment,
regulator mapping or operating limits have been verified for Annibale.

## Source and scope

The starting point is the GPLv2 [Dada OS4 community reconstruction](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/ported/mca_pwm_fan).
No MCA PWM fan source was found in the MiCode Xiaomi_Kernel_OpenSource trees
annibale-w-oss (f66f8c8bcbe38044fab61d44ea7f7c224f82b3ea), dada-v-oss
(afb5a488a44e7e980b2ef7b4c145703cfcb7aac5) or dijun-v-oss
(0b426219a9a24b56c1593ebc84edb8a3f3b897b0). The normal hwmon driver
does not implement the MCA ABI.

Both copies of the supplied HyperOS module have the same SHA-256 digest.
Only its vendor_dlkm list requests the module. There is no AOSP counterpart
in the supplied load lists. The stock aliases are platform:pwm-fan,
of:N*T*Cxm,xm-pwm-fan and of:N*T*Cxm,xm-pwm-fanC*. The platform alias
alone cannot pass this candidate's matching check. No compatible property
containing xm,xm-pwm-fan appeared in the eight parsed vendor_boot device
trees or the single dtbo overlay. File presence does not establish hardware
support.

## Review boundary

- Uses the real mca-oss headers and public APIs. No generated dependency,
  type-layout offset, symbol version or metadata override is included.
- The frequency, LDO request, duty map, adjustment thresholds and protection
  events come from the reference. These are unverified accessory values.
  In particular, regulator mode reporting still needs hardware confirmation.
- Rejects malformed explicit tables and already-active PWM or regulator
  resources. Probe does not enable a rail or apply a PWM state.
- Initializes work before notification registration. Overcurrent handling
  is deferred outside the regulator callback. Startup errors attempt to
  unwind an owned enable. Shutdown removes both callback producers before
  synchronous work cancellation and is idempotent.
- The same-build MCA providers export all eleven required names.
  Comparing the actual ARM64 #SYMVER output with the original OS4 imports
  found five equal records and six differing records. Differences affect
  __mca_log_err, __mca_log_info, mca_get_hwid_info, mca_parse_dts_u32,
  mca_parse_dts_u32_count and mca_parse_dts_u32_array. Do not mix providers
  from the two builds.

## Offline checks

Use a scratch source copy and the prepared 6.6.144 ARM64 Annibale build.

```sh
make -C "$KERNEL_SRC" O="$KERNEL_OUT" ARCH=arm64 LLVM=1 M="$PWD" W=1 mca_pwm_fan.o
python3 -B ../../../tools/tests/test_annibale_fan_review.py
```

The host harness injects mocked failures in the voltage request, enable
and both startup PWM steps. It also checks callback publication order,
probe unwind after sysfs failure and repeated teardown. It cannot establish
electrical safety, timing, actual provider behavior or module compatibility.
No device access is performed by these checks.
