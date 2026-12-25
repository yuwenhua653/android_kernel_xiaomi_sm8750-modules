// SPDX-License-Identifier: GPL-2.0
/*
 * ST54SPI GPIO driver
 * Copyright (C) 2021 ST Microelectronics S.A.
 * Copyright (c) 2022-2024 Qualcomm Innovation Center, Inc. All rights reserved.
 *  * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA
 *
 **********************************************************************************/

/*
 * Keep the original raw GPIO ioctl ABI. Retain a reference for each live
 * file and serialize detach with ioctl/release. No GPIO changes in probe.
 */
#include <linux/delay.h>
#include <linux/gpio.h>
#include <linux/kref.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/of_gpio.h>
#include <linux/platform_device.h>
#include <linux/slab.h>

#define ST54SPI_GET_GPIO _IOW(0xEB, 0x01, unsigned int)
#define ST54SPI_SET_GPIO _IOW(0xEB, 0x02, unsigned int)

static bool enable_st54;
module_param(enable_st54, bool, 0400);

struct st54spi {
	struct miscdevice misc;
	struct kref refs;
	struct mutex lock;
	int gpio;
	bool opened;
	bool removed;
};

static void st54spi_free(struct kref *ref)
{
	struct st54spi *st = container_of(ref, struct st54spi, refs);

	kfree(st);
}

static long st54spi_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct st54spi *st = file->private_data;
	long ret = 0;

	mutex_lock(&st->lock);
	if (st->removed) {
		ret = -ENODEV;
	} else if (cmd == ST54SPI_GET_GPIO) {
		ret = gpio_get_value_cansleep(st->gpio);
	} else if (cmd == ST54SPI_SET_GPIO && arg <= 1) {
		gpio_set_value_cansleep(st->gpio, arg);
		if (!arg)
			usleep_range(3000, 3001);
	} else {
		ret = -ENOIOCTLCMD;
	}
	mutex_unlock(&st->lock);
	return ret;
}

static int st54spi_open(struct inode *inode, struct file *file)
{
	struct st54spi *st = container_of(file->private_data, struct st54spi, misc);
	int ret;

	mutex_lock(&st->lock);
	if (st->removed)
		ret = -ENODEV;
	else if (st->opened)
		ret = -EBUSY;
	else
		ret = gpio_request_one(st->gpio, GPIOF_OUT_INIT_LOW, "gpio-power_nreset");
	if (!ret) {
		kref_get(&st->refs);
		st->opened = true;
		file->private_data = st;
	}
	mutex_unlock(&st->lock);
	return ret;
}

static int st54spi_release(struct inode *inode, struct file *file)
{
	struct st54spi *st = file->private_data;

	mutex_lock(&st->lock);
	if (st->opened)
		gpio_free(st->gpio);
	st->opened = false;
	mutex_unlock(&st->lock);
	kref_put(&st->refs, st54spi_free);
	return 0;
}

static const struct file_operations st54spi_fops = {
	.owner = THIS_MODULE,
	.open = st54spi_open,
	.release = st54spi_release,
	.unlocked_ioctl = st54spi_ioctl,
#ifdef CONFIG_COMPAT
	.compat_ioctl = st54spi_ioctl,
#endif
	.llseek = no_llseek,
};

static int st54spi_probe(struct platform_device *pdev)
{
	struct device_node *np = pdev->dev.of_node;
	struct st54spi *st;
	int gpio, ret;

	if (!enable_st54 || !of_device_is_available(np) ||
	    !of_device_is_compatible(np, "st,st54spi_gpio"))
		return -ENODEV;
	gpio = of_get_named_gpio(np, "gpio-power_nreset", 0);
	if (!gpio_is_valid(gpio))
		return gpio < 0 ? gpio : -EINVAL;
	st = kzalloc(sizeof(*st), GFP_KERNEL);
	if (!st)
		return -ENOMEM;
	kref_init(&st->refs);
	mutex_init(&st->lock);
	st->gpio = gpio;
	st->misc.parent = &pdev->dev;
	st->misc.name = "st54spi_gpio";
	st->misc.minor = MISC_DYNAMIC_MINOR;
	st->misc.fops = &st54spi_fops;
	st->misc.mode = 0600;
	ret = misc_register(&st->misc);
	if (ret) {
		kref_put(&st->refs, st54spi_free);
		return ret;
	}
	platform_set_drvdata(pdev, st);
	return 0;
}

static void st54spi_remove(struct platform_device *pdev)
{
	struct st54spi *st = platform_get_drvdata(pdev);

	misc_deregister(&st->misc);
	mutex_lock(&st->lock);
	st->removed = true;
	if (st->opened)
		gpio_free(st->gpio);
	st->opened = false;
	mutex_unlock(&st->lock);
	kref_put(&st->refs, st54spi_free);
}

static const struct of_device_id st54spi_gpio_of_match[] = {
	{ .compatible = "st,st54spi_gpio" },
	{}
};
MODULE_DEVICE_TABLE(of, st54spi_gpio_of_match);

static struct platform_driver st54spi_gpio_driver = {
	.driver = {
		.name = "st54spi_gpio",
		.of_match_table = st54spi_gpio_of_match,
	},
	.probe = st54spi_probe,
	.remove_new = st54spi_remove,
};

static int __init st54spi_init(void)
{
	if (!enable_st54)
		return -ENODEV;
	return platform_driver_register(&st54spi_gpio_driver);
}
module_init(st54spi_init);

static void __exit st54spi_exit(void)
{
	platform_driver_unregister(&st54spi_gpio_driver);
}
module_exit(st54spi_exit);

MODULE_AUTHOR("STMicroelectronics");
MODULE_DESCRIPTION("ST54SPI GPIO development variant");
MODULE_LICENSE("GPL v2");
MODULE_ALIAS("st54spi_gpio");
