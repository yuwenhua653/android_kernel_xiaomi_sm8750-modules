/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_PUMP_READ_H
#define ANNIBALE_PUMP_READ_H

/*
 * Readable fields only. See MiCode's SY6541_REG_0B, SY6541_REG_0E
 * and the corresponding SC8581/SC8585 headers in this kernel tree.
 * Do not sample registers with potentially latched/clear-on-read flags.
 */
struct pump_snapshot {
	const char *chip;
	unsigned int charge_enabled;
	unsigned int mode;
	int sync_enabled; /* SC8585 only */
};

typedef int (*pump_read_fn)(void *data, unsigned char reg);

static inline int pump_snapshot_read(void *data, pump_read_fn read_byte,
				     struct pump_snapshot *out)
{
	int id, config, mode, again;

	id = read_byte(data, 0x6e);
	if (id < 0)
		return id;
	if (id != 0x85 && id != 0x46)
		return -ENODEV;
	config = read_byte(data, 0x0b);
	if (config < 0)
		return config;
	mode = read_byte(data, 0x0e);
	if (mode < 0)
		return mode;
	again = read_byte(data, 0x6e);
	if (again < 0)
		return again;
	if (again != id || (mode & 0x08))
		return -EAGAIN;
	out->chip = id == 0x85 ? "SC8585" : "SY6541";
	out->charge_enabled = !!(config & 0x80);
	out->mode = mode & 0x07;
	out->sync_enabled = id == 0x85 ? !!(mode & 0x80) : -1;
	return 0;
}

#endif
