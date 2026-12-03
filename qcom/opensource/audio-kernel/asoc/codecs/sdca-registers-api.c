// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2024 Qualcomm Innovation Center, Inc. All rights reserved.
 * Annibale SoundWire Device Class Audio debugfs interface.
 */
#include <asoc/sdca-registers-api.h>
#include <linux/component.h>

#define SDCA_REG_BASE 0x40000000U
#define SDCA_LINE_LEN (sizeof("0x00000000: 0x00\n") - 1)

static bool sdca_valid_address(const struct sdca_regdump_info *dump, u32 address)
{
	int i;

	if (address <= SDCA_REG_BASE)
		return false;
	for (i = 0; i < dump->reg_num; i++)
		if (dump->reg_array[i] == address)
			return true;
	return false;
}

static ssize_t codec_debug_address_read(struct file *file, char __user *buf,
					size_t count, loff_t *pos)
{
	struct sdca_regdump_info *dump = file->private_data;
	char line[16];
	int len;

	len = scnprintf(line, sizeof(line), "0x%x\n", READ_ONCE(dump->reg_address));
	return simple_read_from_buffer(buf, count, pos, line, len);
}

static ssize_t codec_debug_address_write(struct file *file, const char __user *buf,
					 size_t count, loff_t *pos)
{
	struct sdca_regdump_info *dump = file->private_data;
	u32 address;
	int ret;

	ret = kstrtou32_from_user(buf, count, 0, &address);
	if (ret)
		return ret;
	if (!sdca_valid_address(dump, address))
		return -EINVAL;
	WRITE_ONCE(dump->reg_address, address);
	return count;
}

static int sdca_line(struct sdca_regdump_info *dump, u32 address, char *line)
{
	unsigned int value = snd_soc_component_read(dump->component, address);

	return scnprintf(line, SDCA_LINE_LEN + 1, "0x%.8x: 0x%.2x\n",
			 address, value & 0xff);
}

static ssize_t codec_debug_data_read(struct file *file, char __user *buf,
				     size_t count, loff_t *pos)
{
	struct sdca_regdump_info *dump = file->private_data;
	u32 address = READ_ONCE(dump->reg_address);
	char line[SDCA_LINE_LEN + 1];
	int len;

	if (!sdca_valid_address(dump, address))
		return -EINVAL;
	len = sdca_line(dump, address, line);
	return simple_read_from_buffer(buf, count, pos, line, len);
}

static ssize_t codec_debug_data_write(struct file *file, const char __user *buf,
				      size_t count, loff_t *pos)
{
	struct sdca_regdump_info *dump = file->private_data;
	u32 address = READ_ONCE(dump->reg_address);
	u8 value;
	int ret;

	ret = kstrtou8_from_user(buf, count, 0, &value);
	if (ret)
		return ret;
	if (!sdca_valid_address(dump, address))
		return -EINVAL;
	ret = snd_soc_component_update_bits(dump->component, address, 0xff, value);
	return ret < 0 ? ret : (ssize_t)count;
}

static ssize_t codec_debug_registers_dump(struct file *file, char __user *buf,
					  size_t count, loff_t *pos)
{
	struct sdca_regdump_info *dump = file->private_data;
	char line[SDCA_LINE_LEN + 1];
	ssize_t done = 0;

	if (*pos < 0)
		return -EINVAL;
	while (count && *pos < (loff_t)dump->reg_num * SDCA_LINE_LEN) {
		unsigned int index = *pos / SDCA_LINE_LEN;
		loff_t offset = *pos % SDCA_LINE_LEN;
		int len = sdca_line(dump, dump->reg_array[index], line);
		ssize_t n = simple_read_from_buffer(buf + done, count, &offset, line, len);

		if (n <= 0)
			return done ? done : n;
		*pos += n;
		done += n;
		count -= n;
	}
	return done;
}

static const struct file_operations address_ops = {
	.owner = THIS_MODULE, .open = simple_open, .read = codec_debug_address_read,
	.write = codec_debug_address_write, .llseek = default_llseek,
};
static const struct file_operations data_ops = {
	.owner = THIS_MODULE, .open = simple_open, .read = codec_debug_data_read,
	.write = codec_debug_data_write, .llseek = default_llseek,
};
static const struct file_operations registers_ops = {
	.owner = THIS_MODULE, .open = simple_open, .read = codec_debug_registers_dump,
	.llseek = default_llseek,
};

void sdca_devices_debugfs_dentry_create(struct sdca_debugfs_info *files,
					struct sdca_regdump_info *dump)
{
	struct dentry *dir;

	if (!files || !dump || !dump->component || !dump->reg_array || dump->reg_num <= 0)
		return;
	dir = debugfs_create_dir(dev_name(dump->component->dev), NULL);
	if (IS_ERR_OR_NULL(dir))
		return;
	files->sdca_dentry = dir;
	files->address = debugfs_create_file("address", 0444, dir, dump, &address_ops);
	files->data = debugfs_create_file("data", 0444, dir, dump, &data_ops);
	files->registers = debugfs_create_file("registers", 0444, dir, dump, &registers_ops);
	if (IS_ERR_OR_NULL(files->address) || IS_ERR_OR_NULL(files->data) ||
	    IS_ERR_OR_NULL(files->registers))
		sdca_devices_debugfs_dentry_remove(files);
}
EXPORT_SYMBOL_GPL(sdca_devices_debugfs_dentry_create);

void sdca_devices_debugfs_dentry_remove(struct sdca_debugfs_info *files)
{
	if (files) {
		debugfs_remove_recursive(files->sdca_dentry);
		*files = (struct sdca_debugfs_info){};
	}
}
EXPORT_SYMBOL_GPL(sdca_devices_debugfs_dentry_remove);

MODULE_DESCRIPTION("Qualcomm SoundWire SDCA codec register diagnostics");
MODULE_LICENSE("GPL");
