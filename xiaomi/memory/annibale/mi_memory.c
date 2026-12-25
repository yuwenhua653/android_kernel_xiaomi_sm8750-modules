// SPDX-License-Identifier: GPL-2.0-only
/* Read-only Annibale memory inventory. Never keep a raw host across reads. */
#include <linux/device.h>
#include <linux/module.h>
#include <linux/of_platform.h>
#include <linux/pm_runtime.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <scsi/scsi_device.h>
#include <scsi/scsi_host.h>
#include <ufs/ufshcd.h>
#include <asm/unaligned.h>

/* The bootloader supplies these properties. Do not infer DDR from UFS. */
static int ddr_property(const char *name, u32 *value)
{
	struct device_node *memory = of_find_node_by_path("/memory");
	int ret;

	if (!memory)
		return -ENODEV;
	ret = of_property_read_u32(memory, name, value);
	of_node_put(memory);
	return ret ? -ENODATA : 0;
}

static const char *ddr_name(u32 id)
{
	switch (id) {
	case 0x01: return "SAMSUNG";
	case 0x03: return "ELPIDA";
	case 0x05: return "NANYA";
	case 0x06: return "SKHYNIX";
	case 0x0e: return "INTEL";
	case 0x13: return "CXMT";
	case 0xff: return "MICRON";
	default: return "UNKNOWN";
	}
}

static ssize_t ddr_size_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u32 size;
	int ret = ddr_property("ddr_size", &size);

	return ret ? ret : sysfs_emit(buf, "%u\n", size);
}
static DEVICE_ATTR_RO(ddr_size);

static ssize_t ddr_id_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u32 id;
	int ret = ddr_property("ddr_manufacturer_id", &id);

	return ret ? ret : sysfs_emit(buf, "0x%02x\n", id);
}
static DEVICE_ATTR_RO(ddr_id);

static ssize_t ddr_type_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u32 type;
	int ret = ddr_property("ddr_device_type", &type);

	return ret ? ret : sysfs_emit(buf, "0x%x\n", type);
}
static DEVICE_ATTR_RO(ddr_type);

static ssize_t ddr_vendor_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u32 id;
	int ret = ddr_property("ddr_manufacturer_id", &id);

	return ret ? ret : sysfs_emit(buf, "%s\n", ddr_name(id));
}
static DEVICE_ATTR_RO(ddr_vendor);

static struct attribute *ddr_attrs[] = {
	&dev_attr_ddr_id.attr, &dev_attr_ddr_vendor.attr,
	&dev_attr_ddr_type.attr, &dev_attr_ddr_size.attr, NULL,
};

static const struct attribute_group ddr_group = {
	.name = "ddr",
	.attrs = ddr_attrs,
};

/* A device lock keeps the platform driver's binding stable. The host
 * semaphore excludes shutdown and system sleep. Pin the well-known LU
 * under its own host lock before doing any runtime-PM operation.
 */
struct mi_access {
	struct platform_device *pdev;
	struct ufs_hba *hba;
	struct scsi_device *wlun;
};

static struct platform_device *primary_ufs(void)
{
	struct device_node *np;
	struct platform_device *pdev;

	for_each_compatible_node(np, NULL, "qcom,ufshc") {
		if (!of_device_is_available(np) || of_property_read_bool(np, "secondary-storage"))
			continue;
		pdev = of_find_device_by_node(np);
		of_node_put(np);
		return pdev;
	}
	return NULL;
}

static int mi_open(struct mi_access *access, bool descriptors)
{
	struct platform_device *pdev = primary_ufs();
	struct scsi_device *wlun;
	struct ufs_hba *hba;
	unsigned long flags;
	int ret = -EBUSY;

	if (!pdev)
		return -ENODEV;
	if (!device_trylock(&pdev->dev))
		goto put;
	ret = -ENODEV;
	if (!pdev->dev.driver || strcmp(pdev->dev.driver->name, "ufshcd-qcom"))
		goto unlock;
	hba = platform_get_drvdata(pdev);
	if (!hba || hba->dev != &pdev->dev)
		goto unlock;
	ret = -EBUSY;
	if (down_trylock(&hba->host_sem))
		goto unlock;
	if (hba->shutting_down || hba->is_sys_suspended || READ_ONCE(hba->pm_op_in_progress))
		goto release;

	spin_lock_irqsave(hba->host->host_lock, flags);
	wlun = READ_ONCE(hba->ufs_device_wlun);
	if (IS_ERR_OR_NULL(wlun) || hba->ufshcd_state != UFSHCD_STATE_OPERATIONAL)
		ret = -EAGAIN;
	else
		ret = scsi_device_get(wlun);
	spin_unlock_irqrestore(hba->host->host_lock, flags);
	if (ret)
		goto release;

	if (descriptors) {
		ret = pm_runtime_resume_and_get(&wlun->sdev_gendev);
		if (ret < 0) {
			scsi_device_put(wlun);
			goto release;
		}
		/* Runtime resume can race error recovery. Recheck before I/O. */
		spin_lock_irqsave(hba->host->host_lock, flags);
		if (READ_ONCE(hba->ufs_device_wlun) != wlun ||
		    hba->ufshcd_state != UFSHCD_STATE_OPERATIONAL)
			ret = -EAGAIN;
		spin_unlock_irqrestore(hba->host->host_lock, flags);
		if (ret < 0) {
			pm_runtime_put(&wlun->sdev_gendev);
			scsi_device_put(wlun);
			goto release;
		}
	}
	access->pdev = pdev;
	access->hba = hba;
	access->wlun = wlun;
	return 0;
release:
	up(&hba->host_sem);
unlock:
	device_unlock(&pdev->dev);
put:
	put_device(&pdev->dev);
	return ret;
}

static void mi_close(struct mi_access *access, bool descriptors)
{
	if (descriptors)
		pm_runtime_put(&access->wlun->sdev_gendev);
	scsi_device_put(access->wlun);
	up(&access->hba->host_sem);
	device_unlock(&access->pdev->dev);
	put_device(&access->pdev->dev);
}

struct mi_inventory {
	u16 manufacturer;
	unsigned int density;
	char model[64];
	char revision[32];
};

static int mi_descriptor(struct ufs_hba *hba, enum desc_idn id, u8 index,
			 u8 *data, unsigned int min_len)
{
	int ret;

	memset(data, 0, QUERY_DESC_MAX_SIZE);
	ret = ufshcd_read_desc_param(hba, id, index, 0, data, QUERY_DESC_MAX_SIZE);
	if (ret)
		return ret < 0 ? ret : -EIO;
	if (data[0] < min_len || data[1] != id)
		return -EPROTO;
	return 0;
}

/* Model and revision only. No serial number or vendor commands. */
static int mi_text(struct ufs_hba *hba, u8 index, u8 *data, char *dst, size_t size)
{
	unsigned int pos, n = 0;
	int ret;

	if (!index)
		return -ENODATA;
	ret = mi_descriptor(hba, QUERY_DESC_IDN_STRING, index, data, 4);
	if (ret)
		return ret;
	if (data[0] & 1)
		return -EPROTO;
	for (pos = 2; pos < data[0]; pos += 2) {
		u16 ch = get_unaligned_be16(data + pos);

		if (!ch)
			break;
		if (n + 1 >= size)
			return -EOVERFLOW;
		dst[n++] = (ch >= 32 && ch < 127) ? ch : '?';
	}
	while (n && dst[n - 1] == ' ')
		n--;
	dst[n] = '\0';
	return n ? 0 : -ENODATA;
}

static int mi_inventory_read(struct ufs_hba *hba, u8 *data, struct mi_inventory *out)
{
	u8 model, revision, serial;
	u64 blocks;
	int ret;

	ret = mi_descriptor(hba, QUERY_DESC_IDN_DEVICE, 0, data, DEVICE_DESC_PARAM_PRDCT_REV + 1);
	if (ret)
		return ret;
	out->manufacturer = get_unaligned_be16(data + DEVICE_DESC_PARAM_MANF_ID);
	model = data[DEVICE_DESC_PARAM_PRDCT_NAME];
	revision = data[DEVICE_DESC_PARAM_PRDCT_REV];
	serial = data[DEVICE_DESC_PARAM_SN];
	if (serial && (model == serial || revision == serial))
		return -EPROTO;
	ret = mi_descriptor(hba, QUERY_DESC_IDN_GEOMETRY, 0, data, GEOMETRY_DESC_PARAM_DEV_CAP + 8);
	if (ret)
		return ret;
	blocks = get_unaligned_be64(data + GEOMETRY_DESC_PARAM_DEV_CAP);
	/* The geometry descriptor measures capacity in 512-byte sectors. */
	if (!blocks || blocks > (1ULL << 52))
		return -ERANGE;
	out->density = 1U << fls64((blocks - 1) >> 21);
	ret = mi_text(hba, model, data, out->model, sizeof(out->model));
	if (ret)
		return ret;
	return mi_text(hba, revision, data, out->revision, sizeof(out->revision));
}

static int mv_show(struct seq_file *seq, void *unused)
{
	struct mi_inventory inv;
	struct mi_access access;
	u32 id, size;
	u8 *data;
	int ret;
	/* DDR properties are optional bootloader additions. */
	bool have_ddr = !ddr_property("ddr_manufacturer_id", &id) &&
			!ddr_property("ddr_size", &size);

	data = kmalloc(QUERY_DESC_MAX_SIZE, GFP_KERNEL);
	if (!data)
		return -ENOMEM;
	ret = mi_open(&access, true);
	if (!ret) {
		ret = mi_inventory_read(access.hba, data, &inv);
		mi_close(&access, true);
	}
	kfree(data);
	if (ret)
		return ret;
	if (have_ddr)
		seq_printf(seq, "D: 0x%02x %u\n", id, size);
	seq_printf(seq, "U: 0x%04x %u %s %s\n",
		   inv.manufacturer, inv.density, inv.model, inv.revision);
	return 0;
}

struct mi_field {
	u8 offset;
	u8 width;
	const char *name;
};

static const struct mi_field health_fields[] = {
	{ HEALTH_DESC_PARAM_LEN, 1, "bLength" },
	{ HEALTH_DESC_PARAM_TYPE, 1, "bDescriptorType" },
	{ HEALTH_DESC_PARAM_EOL_INFO, 1, "bPreEOLInfo" },
	{ HEALTH_DESC_PARAM_LIFE_TIME_EST_A, 1, "bDeviceLifeTimeEstA" },
	{ HEALTH_DESC_PARAM_LIFE_TIME_EST_B, 1, "bDeviceLifeTimeEstB" },
};

static const struct mi_field device_fields[] = {
	{ DEVICE_DESC_PARAM_LEN, 1, "bLength" },
	{ DEVICE_DESC_PARAM_TYPE, 1, "bDescriptorType" },
	{ DEVICE_DESC_PARAM_DEVICE_TYPE, 1, "bDevice" },
	{ DEVICE_DESC_PARAM_DEVICE_CLASS, 1, "bDeviceClass" },
	{ DEVICE_DESC_PARAM_DEVICE_SUB_CLASS, 1, "bDeviceSubClass" },
	{ DEVICE_DESC_PARAM_PRTCL, 1, "bProtocol" },
	{ DEVICE_DESC_PARAM_NUM_LU, 1, "bNumberLU" },
	{ DEVICE_DESC_PARAM_NUM_WLU, 1, "bNumberWLU" },
	{ DEVICE_DESC_PARAM_BOOT_ENBL, 1, "bBootEnable" },
	{ DEVICE_DESC_PARAM_SPEC_VER, 2, "wSpecVersion" },
	{ DEVICE_DESC_PARAM_MANF_DATE, 2, "wManufactureDate" },
	{ DEVICE_DESC_PARAM_MANF_ID, 2, "wManufacturerID" },
	{ DEVICE_DESC_PARAM_Q_DPTH, 1, "bQueueDepth" },
	{ DEVICE_DESC_PARAM_DEV_VER, 2, "wDeviceVersion" },
};

static ssize_t mi_dump(enum desc_idn id, const struct mi_field *fields, int count, char *buf)
{
	struct mi_access access;
	u8 *data;
	int i, ret, len = 0;

	data = kmalloc(QUERY_DESC_MAX_SIZE, GFP_KERNEL);
	if (!data)
		return -ENOMEM;
	ret = mi_open(&access, true);
	if (!ret) {
		ret = mi_descriptor(access.hba, id, 0, data, 2);
		mi_close(&access, true);
	}
	if (ret)
		goto out;
	for (i = 0; i < count; i++) {
		const struct mi_field *f = fields + i;
		u16 value;

		if (f->offset + f->width > data[0]) {
			ret = -EPROTO;
			goto out;
		}
		value = f->width == 2 ? get_unaligned_be16(data + f->offset) : data[f->offset];
		len += sysfs_emit_at(buf, len, "Device Descriptor[Byte offset 0x%x]: %s = 0x%x\n",
				     f->offset, f->name, value);
	}
	ret = len;
out:
	kfree(data);
	return ret;
}

static ssize_t dump_health_desc_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return mi_dump(QUERY_DESC_IDN_HEALTH, health_fields, ARRAY_SIZE(health_fields), buf);
}
static DEVICE_ATTR_RO(dump_health_desc);

static ssize_t dump_device_desc_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return mi_dump(QUERY_DESC_IDN_DEVICE, device_fields, ARRAY_SIZE(device_fields), buf);
}
static DEVICE_ATTR_RO(dump_device_desc);

static const char * const event_names[UFS_EVT_CNT] = {
	[UFS_EVT_PA_ERR] = "pa_error", [UFS_EVT_DL_ERR] = "dl_error",
	[UFS_EVT_NL_ERR] = "nl_error", [UFS_EVT_TL_ERR] = "tl_error",
	[UFS_EVT_DME_ERR] = "dme_error", [UFS_EVT_AUTO_HIBERN8_ERR] = "auto_hibern8",
	[UFS_EVT_FATAL_ERR] = "fatal_error", [UFS_EVT_LINK_STARTUP_FAIL] = "link_startup_fail",
	[UFS_EVT_RESUME_ERR] = "resume_error", [UFS_EVT_SUSPEND_ERR] = "suspend_error",
	[UFS_EVT_DEV_RESET] = "device_reset", [UFS_EVT_HOST_RESET] = "host_reset",
	[UFS_EVT_ABORT] = "abort",
};

static ssize_t show_hba_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mi_access access;
	int i, len = 0;
	int ret = mi_open(&access, false);

	if (ret)
		return ret;
	for (i = 0; i < ARRAY_SIZE(event_names); i++) {
		if (event_names[i])
			len += sysfs_emit_at(buf, len, "ufs_event_%s_cnt = %llu\n",
					event_names[i], READ_ONCE(access.hba->ufs_stats.event[i].cnt));
	}
	mi_close(&access, false);
	return len;
}
static DEVICE_ATTR_RO(show_hba);

static struct attribute *ufs_attrs[] = {
	&dev_attr_dump_health_desc.attr, &dev_attr_dump_device_desc.attr, &dev_attr_show_hba.attr,
	NULL,
};
static const struct attribute_group ufs_group = {
	.name = "ufshcd0",
	.attrs = ufs_attrs,
};
static const struct attribute_group *groups[] = { &ddr_group, &ufs_group, NULL };
static struct class *mi_class;
static struct device *mi_device;
static struct proc_dir_entry *mv_entry;

static int __init mi_memory_init(void)
{
	int ret;

	mi_class = class_create("mi_memory");
	if (IS_ERR(mi_class))
		return PTR_ERR(mi_class);
	mi_device = device_create_with_groups(mi_class, NULL, 0, NULL, groups, "mi_memory_device");
	if (IS_ERR(mi_device)) {
		ret = PTR_ERR(mi_device);
		goto destroy;
	}
	mv_entry = proc_create_single("mv", 0444, NULL, mv_show);
	if (mv_entry)
		return 0;
	ret = -ENOMEM;
	device_unregister(mi_device);
destroy:
	class_destroy(mi_class);
	return ret;
}

static void __exit mi_memory_exit(void)
{
	proc_remove(mv_entry);
	device_unregister(mi_device);
	class_destroy(mi_class);
}

module_init(mi_memory_init);
module_exit(mi_memory_exit);
MODULE_DESCRIPTION("Annibale DDR and UFS health inventory");
MODULE_LICENSE("GPL");
