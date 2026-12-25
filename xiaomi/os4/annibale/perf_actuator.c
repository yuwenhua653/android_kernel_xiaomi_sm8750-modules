// SPDX-License-Identifier: GPL-2.0-only
/* Independent command dispatcher for the two XRing-style user interfaces. */
#include <linux/capability.h>
#include <linux/compat.h>
#include <linux/miscdevice.h>
#include "os4.h"

static DECLARE_RWSEM(registry_lock);
static struct os4_command actuator[42], fbt[12];

static int change(struct os4_command *table, unsigned int limit,
		  unsigned int cmd, os4_handler fn, bool remove)
{
	unsigned int slot = _IOC_NR(cmd);
	int ret = 0;

	if (_IOC_TYPE(cmd) != 'x' || slot >= limit || !_IOC_SIZE(cmd) || (!remove && !fn))
		return -EINVAL;
	down_write(&registry_lock);
	if (remove) {
		if (table[slot].cmd != cmd)
			ret = -ENOENT;
		else
			table[slot] = (struct os4_command){};
	} else if (table[slot].fn) {
		ret = -EBUSY;
	} else {
		table[slot] = (struct os4_command){ cmd, fn };
	}
	up_write(&registry_lock);
	return ret;
}

int register_perf_actuator(unsigned int cmd, os4_handler fn)
{
	return change(actuator, ARRAY_SIZE(actuator), cmd, fn, false);
}
EXPORT_SYMBOL_GPL(register_perf_actuator);

int unregister_perf_actuator(unsigned int cmd)
{
	return change(actuator, ARRAY_SIZE(actuator), cmd, NULL, true);
}
EXPORT_SYMBOL_GPL(unregister_perf_actuator);

int register_xr_fbt(unsigned int cmd, os4_handler fn)
{
	return change(fbt, ARRAY_SIZE(fbt), cmd, fn, false);
}
EXPORT_SYMBOL_GPL(register_xr_fbt);

int unregister_xr_fbt(unsigned int cmd)
{
	return change(fbt, ARRAY_SIZE(fbt), cmd, NULL, true);
}
EXPORT_SYMBOL_GPL(unregister_xr_fbt);

static struct miscdevice main_dev;
static long dispatch(struct file *file, unsigned int cmd, unsigned long arg)
{
	bool main = file->private_data == &main_dev;
	struct os4_command *table = main ? actuator : fbt;
	unsigned int slot = _IOC_NR(cmd);
	long ret = -ENOTTY;

	if (!capable(CAP_SYS_NICE))
		return -EPERM;
	if (_IOC_TYPE(cmd) != 'x' || slot >= (main ? ARRAY_SIZE(actuator) : ARRAY_SIZE(fbt)))
		return -ENOTTY;

	/* Unregister takes the write lock and waits out in-flight handlers. */
	down_read(&registry_lock);
	if (table[slot].fn && table[slot].cmd == cmd)
		ret = table[slot].fn((void __user *)arg);
	up_read(&registry_lock);
	return ret;
}

static const struct file_operations perf_ops = {
	.owner = THIS_MODULE,
	.unlocked_ioctl = dispatch,
#ifdef CONFIG_COMPAT
	.compat_ioctl = compat_ptr_ioctl,
#endif
};

static struct miscdevice main_dev = {
	.minor = MISC_DYNAMIC_MINOR, .name = "xr_perf_actuator",
	.fops = &perf_ops, .mode = 0600,
};

static struct miscdevice fbt_dev = {
	.minor = MISC_DYNAMIC_MINOR, .name = "xr_fbt",
	.fops = &perf_ops, .mode = 0600,
};

static int __init perf_start(void)
{
	int ret = misc_register(&main_dev);

	if (ret)
		return ret;
	ret = misc_register(&fbt_dev);
	if (ret)
		misc_deregister(&main_dev);
	return ret;
}

static void __exit perf_stop(void)
{
	misc_deregister(&fbt_dev);
	misc_deregister(&main_dev);
}
module_init(perf_start);
module_exit(perf_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale privileged performance actuator and FBT command registry");
