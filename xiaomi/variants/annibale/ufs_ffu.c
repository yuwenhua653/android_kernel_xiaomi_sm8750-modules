// SPDX-License-Identifier: GPL-2.0-only
/*
 * UFS field firmware update capability and last status inspection only.
 * Host access follows xiaomi/memory/annibale/mi_memory.c. No firmware
 * tables, vendor partitions, SCSI write commands or reboot handlers.
 */
#include <linux/device.h>
#include <linux/module.h>
#include <linux/of_platform.h>
#include <linux/pm_runtime.h>
#include <linux/slab.h>
#include <scsi/scsi_device.h>
#include <scsi/scsi_host.h>
#include <ufs/ufshcd.h>
#include <asm/unaligned.h>

#include "ffu_read.h"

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

/* Revision only. No serial number or vendor commands. */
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

static bool enable_query;
module_param(enable_query, bool, 0400);
MODULE_PARM_DESC(enable_query, "Allow explicit UFS descriptor and FFU status reads in a development build");

static int ffu_get(char *buf, const struct kernel_param *kp)
{
	struct mi_access access;
	struct ffu_device report;
	char revision[32];
	u8 data[QUERY_DESC_MAX_SIZE];
	u32 status = 0;
	int ret;

	if (!enable_query)
		return -EACCES;
	ret = mi_open(&access, true);
	if (ret)
		return ret;
	ret = mi_descriptor(access.hba, QUERY_DESC_IDN_DEVICE, 0, data,
			    DEVICE_DESC_PARAM_PRDCT_REV + 1);
	if (ret)
		goto close;
	ret = ffu_parse_device(data, sizeof(data), &report);
	if (ret)
		goto close;
	ret = mi_text(access.hba, report.revision_index, data, revision, sizeof(revision));
	if (ret)
		goto close;

	/* Keep the raw feature byte and status instead of inferring eligibility. */
	ret = ufshcd_query_attr_retry(access.hba, UPIU_QUERY_OPCODE_READ_ATTR,
				QUERY_ATTR_IDN_FFU_STATUS, 0, 0, &status);
	if (ret) {
		if (ret > 0)
			ret = -EIO;
		goto close;
	}
	ret = scnprintf(buf, PAGE_SIZE,
			"manufacturer=%04x spec=%04x features=%02x ffu_timeout=%u ffu_status=%u revision=%s\n",
			report.manufacturer, report.spec, report.features,
			report.timeout, status, revision);
close:
	mi_close(&access, true);
	return ret;
}

static const struct kernel_param_ops ffu_ops = { .get = ffu_get };
module_param_cb(capabilities, &ffu_ops, NULL, 0400);

static int __init ffu_diag_init(void)
{
	return enable_query ? 0 : -ENODEV;
}
module_init(ffu_diag_init);

static void __exit ffu_diag_exit(void)
{
	/* Every read has already dropped the host reference. */
}
module_exit(ffu_diag_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Partial UFS FFU capability, firmware revision and status diagnostic");
