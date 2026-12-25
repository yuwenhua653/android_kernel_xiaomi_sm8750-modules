/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_FFU_READ_H
#define ANNIBALE_FFU_READ_H

struct ffu_device {
	unsigned int manufacturer;
	unsigned int spec;
	unsigned int features;
	unsigned int timeout;
	unsigned int revision_index;
};

/* Only the revision may be fetched. Reject any serial number index alias. */
static inline int ffu_parse_device(const unsigned char *d, unsigned int size,
				   struct ffu_device *out)
{
	if (size <= DEVICE_DESC_PARAM_PRDCT_REV ||
	    d[0] <= DEVICE_DESC_PARAM_PRDCT_REV || d[0] > size ||
	    d[1] != QUERY_DESC_IDN_DEVICE)
		return -EPROTO;
	if (!d[DEVICE_DESC_PARAM_PRDCT_REV])
		return -ENODATA;
	if (d[DEVICE_DESC_PARAM_PRDCT_REV] == d[DEVICE_DESC_PARAM_SN])
		return -EPROTO;
	out->manufacturer = get_unaligned_be16(d + DEVICE_DESC_PARAM_MANF_ID);
	out->spec = get_unaligned_be16(d + DEVICE_DESC_PARAM_SPEC_VER);
	out->features = d[DEVICE_DESC_PARAM_UFS_FEAT];
	out->timeout = d[DEVICE_DESC_PARAM_FFU_TMT];
	out->revision_index = d[DEVICE_DESC_PARAM_PRDCT_REV];
	return 0;
}
#endif
