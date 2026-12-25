# Annibale memory inventory

The read-only names and output format follow
[MiCode erhu-w-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/2d19e01a5a6b48d74bff97be72cd43404b2e0f58/drivers/scsi/mi_ufs/mi-memory).
The driver uses the typed UFS host, SCSI, PM and device tree APIs in this
kernel. Only the primary Qualcomm controller is eligible. Module insertion
registers attributes without waiting for storage or sending a command.

On a read of `/proc/mv`, D reports the DDR manufacturer and size supplied
by the bootloader. If either property is missing, D is omitted. Individual
DDR attributes under `/sys/class/mi_memory/mi_memory_device/ddr` report
missing properties as errors. U reports the manufacturer ID, capacity
class in GiB rounded up to a power of two, model and revision. Capacity
class is based on raw 512-byte sectors, independent of filesystem size.
The driver checks descriptor type and length and rejects a model or
revision index matching the serial index. Do not use the inventory as a
synchronous boot prerequisite. Descriptor reads can wake a suspended LU
or wait for storage error recovery.

The ufshcd0 group exposes selected standard device and health fields and
host events. No vendor-specific SCSI requests, raw descriptors, serial
strings, firmware update controls or controller pointers are exposed.
Stock private UFS extensions and tools that require them remain unverified.
