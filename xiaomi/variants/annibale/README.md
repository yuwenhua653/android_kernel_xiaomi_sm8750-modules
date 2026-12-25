# Annibale isolated driver builds

Keep this directory out of the boot and vendor module lists. None of these
objects has been qualified on a K90. A successful build, matching alias or
matching CRC for a shared import does not establish interchangeability.
All five module entry points reject default insertion with ENODEV.

| Object | Implemented scope | Remaining qualification |
| --- | --- | --- |
| rsmc_driver | MiCode X801 SPI transport, generic netlink, timers and message loop. The selector requires an explicit opt-in, an available xiaomi_rsmc node and the rsmc_enable_x801 property. | No matching node in the checked Annibale trees. The userspace protocol, board power sequencing and device firmware require validation on an X801 board. No firmware is distributed. |
| stm_nfc_i2c | ST21NFC I2C and ioctl implementation with mandatory secure peripheral query via smcinvoke_dlkm. Only an explicitly non-secure result allows normal I/O. The bus address is read-only. | Requires a matching st,st21nfc node and opt-in. The checked Annibale trees use a different NFC controller. Validate the HAL, secure transitions, interrupt and suspend behavior before deployment. |
| stm_st54se_gpio | The ST54 reset GPIO and raw scalar ioctls. The GPIO is requested on exclusive open and released on close or detach. | Requires a matching st,st54spi_gpio node and opt-in. No product-name exception is inferred from a different board. The stock HyperOS hwid dependency is absent. |
| sc8581_sy6541 | **Partial, read-only.** Recognizes 0x85 and 0x46, reads charge-enable and mode bits, and reports the SC8585 sync bit. Rechecks identity and rejects a reset in progress. | No device binding, MCA provider, fault acknowledgement, ADC configuration or threshold programming. The actual installed master is unconfirmed. Keep the main charge-pump driver and policy checks unchanged. |
| ufs_ffu | **Partial, read-only.** Reports the standard device descriptor fields, revision string, FFU timeout and FFU status attribute. | No eligibility claim, image list, vendor partition access, download, update, reboot or recovery path. A verified device-specific firmware and recovery procedure would be required for updates. |

The two diagnostics use root-readable parameters only after explicit opt-in.
Reading them initiates a fresh query. Loading them never initiates bus access.
The pump query targets only an existing available master at address 0x6e
with role 0. The UFS query pins the primary controller and well-known LU for
the duration of the read and rejects revision indices that alias a serial
number. Neither object implements the full vendor service of the same name.

## Source provenance

- MiCode/Xiaomi_Kernel_OpenSource, annibale-w-oss,
  [f66f8c8b](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/f66f8c8bcbe38044fab61d44ea7f7c224f82b3ea/drivers/rsmc).
  The GPL module was adapted for synchronous startup, explicit entry and OF
  guards, serialized message queues, bounded requests, sender validation,
  worker cleanup and interrupt release.
- OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8750,
  [a85bac41](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8750/tree/a85bac41e21a790e216039cde1d34a6c5d6416d1/vendor/st/opensource).
  ST and Qualcomm GPL sources under driver/nfc, driver/include/uapi/linux/nfc
  and eSE-driver. ST54 uses a rewritten lifetime-safe miscdevice interface
  preserving the public driver name, device node, GPIO property and ioctls.
- MiCode/MTK_kernel_device_modules, bsp-klee-w-oss,
  [b9d51e84](https://github.com/MiCode/MTK_kernel_device_modules/tree/b9d51e845272ec001a1312a89881bf88c660ea95/drivers/power/supply).
  Only the SY6541 and SC8585 readback definitions were used alongside the
  corresponding SC8581/SC8585 definitions in the Annibale MCA tree.
- The UFS access code is based on xiaomi/memory/annibale/mi_memory.c in
  this repository and the kernel UFS query API. The
  [MiCode FFU implementation](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/2d19e01a5a6b48d74bff97be72cd43404b2e0f58/drivers/scsi/mi_ufs/mi_ffu)
  was examined for scope only. No update payload or flash logic was imported.

## Validation

Build as a separate external module directory against the matching ARM64
kernel output, providing the securemsm external Module.symvers when built
outside the full vendor tree. Preserve the qcom source layout used by Kbuild.
From the module repository root run the host tests without a connected phone.

```sh
python3 -B tools/tests/test_annibale_variants.py -v
```

The tests compile the same C readback helpers with synthetic inputs. They
cover unrecognized IDs, bus failures, register order, differing device
identity, reset, all mode bytes, malformed descriptors and serial index
aliasing. Source checks cover the default opt-outs and query-only boundaries.
