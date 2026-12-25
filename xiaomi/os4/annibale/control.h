/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_OS4_CONTROL_H
#define ANNIBALE_OS4_CONTROL_H
#include <linux/capability.h>
#include <linux/kobject.h>
#include <linux/sysfs.h>

static inline int os4_publish(struct kobject **dir, const char *name,
			      struct kobj_attribute *attr)
{
	int ret;

	*dir = kobject_create_and_add(name, kernel_kobj);
	if (!*dir)
		return -ENOMEM;
	ret = sysfs_create_file(*dir, &attr->attr);
	if (ret) {
		kobject_put(*dir);
		*dir = NULL;
	}
	return ret;
}

static inline void os4_unpublish(struct kobject *dir, struct kobj_attribute *attr)
{
	sysfs_remove_file(dir, &attr->attr);
	kobject_put(dir);
}

static inline int os4_parse_switch(const char *buf, size_t count, unsigned int bit,
				   int capability, bool *state)
{
	unsigned int requested;

	if (!capable(capability))
		return -EPERM;
	if (!count || count > 16 || memchr(buf, '\0', count) ||
	    kstrtouint(buf, 0, &requested))
		return -EINVAL;
	if (requested && requested != bit)
		return -EOPNOTSUPP;
	*state = requested == bit;
	return 0;
}
#endif
