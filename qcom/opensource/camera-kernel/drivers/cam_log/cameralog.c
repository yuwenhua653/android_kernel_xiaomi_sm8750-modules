// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Xiaomi CameraSkyNet log device.
 * Based on MiCode/vendor_qcom_opensource_camera-kernel annibale-w-oss,
 * commit 90523a7223f3ad562871414cd5997ece2d5a3c60, drivers/cam_log/cam_log.c.
 */
#define pr_fmt(fmt) KBUILD_MODNAME ": " fmt
#define DEBUG

#include <linux/cred.h>
#include <linux/device.h>
#include <linux/fs.h>
#include <linux/ioctl.h>
#include <linux/kfifo.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/poll.h>
#include <linux/sched.h>
#include <linux/string.h>
#include <linux/uaccess.h>
#include "cam_log.h"

#define CAMLOG_DEV_NAME "camlog"
#define IOCTL_CMD_LOG_SWITCH      _IOW('M', 1, int)
#define IOCTL_CMD_DUMP            _IOW('M', 2, int)
#define IOCTL_CMD_SET_DEBUG_LEVEL _IOW('M', 3, int)
#define IOCTL_CMD_READ_KFIFO_CNT  _IOR('M', 4, int)
#define IOCTL_CMD_READ_LAST_MSG   _IOR('M', 5, char *)
#define IOCTL_CMD_SET_DEBUG_ON    _IOW('M', 6, int)
#define IOCTL_CMD_SET_DEBUG_OFF   _IOW('M', 7, int)

static DEFINE_MUTEX(camlog_lock);
static DECLARE_WAIT_QUEUE_HEAD(camlog_wait);
static struct kfifo message_kfifo;
/* Message-sized scratch buffers are shared under camlog_lock. */
static struct camlog_dev input;
static struct camlog_dev output;
static struct camlog_dev last_write;
static uid_t last_reader_uid;
static pid_t last_reader_pid;
static int debug_level;
static int camlog_major;
static struct class *camlog_class;

void camlog_send_message(void)
{
	pr_debug("camlog_send_message\n");
}
EXPORT_SYMBOL(camlog_send_message);

static ssize_t cameralog_write(struct file *file, const char __user *buf,
			       size_t count, loff_t *pos)
{
	size_t len = min_t(size_t, count, sizeof(input.m_camlog_message) - 1);
	ssize_t ret = 0;

	if (!len)
		return 0;
	mutex_lock(&camlog_lock);
	memset(&input, 0, sizeof(input));
	if (copy_from_user(input.m_camlog_message, buf, len)) {
		ret = -EFAULT;
		goto out;
	}
	len = strnlen(input.m_camlog_message, len);
	if (!len)
		goto out;
	input.writer_uid = from_kuid(&init_user_ns, current_uid());
	input.writer_pid = task_pid_nr(current);
	if (kfifo_avail(&message_kfifo) < sizeof(input) &&
	    kfifo_out(&message_kfifo, &output, sizeof(output)) != sizeof(output)) {
		ret = -EIO;
		goto out;
	}
	if (kfifo_in(&message_kfifo, &input, sizeof(input)) != sizeof(input)) {
		ret = -EIO;
		goto out;
	}
	last_write = input;
	if (debug_level > 0)
		pr_debug("write %zu bytes\n", len);
	ret = len;
out:
	mutex_unlock(&camlog_lock);
	if (ret > 0)
		wake_up_interruptible(&camlog_wait);
	return ret;
}

static ssize_t cameralog_read(struct file *file, char __user *buf,
			      size_t count, loff_t *pos)
{
	size_t len;
	ssize_t ret = 0;

	if (!count)
		return 0;
	mutex_lock(&camlog_lock);
	if (!kfifo_len(&message_kfifo))
		goto out;
	if (kfifo_out_peek(&message_kfifo, &output, sizeof(output)) != sizeof(output)) {
		ret = -EIO;
		goto out;
	}
	len = strnlen(output.m_camlog_message, sizeof(output.m_camlog_message));
	if (count < len) {
		ret = -EMSGSIZE;
		goto out;
	}
	if (copy_to_user(buf, output.m_camlog_message, len)) {
		ret = -EFAULT;
		goto out;
	}
	if (kfifo_out(&message_kfifo, &output, sizeof(output)) != sizeof(output)) {
		ret = -EIO;
		goto out;
	}
	last_reader_uid = from_kuid(&init_user_ns, current_uid());
	last_reader_pid = task_pid_nr(current);
	if (debug_level > 0)
		pr_debug("read %zu bytes\n", len);
	ret = len;
out:
	mutex_unlock(&camlog_lock);
	return ret;
}

static void cameralog_dump_locked(void)
{
	pr_debug("version 2.0; last writer %u/%d, reader %u/%d, last message %s\n",
		 last_write.writer_uid, last_write.writer_pid,
		 last_reader_uid, last_reader_pid, last_write.m_camlog_message);
	while (kfifo_out(&message_kfifo, &output, sizeof(output)) == sizeof(output))
		pr_debug("%u\t%d\t%s\n", output.writer_uid, output.writer_pid,
			 output.m_camlog_message);
}

static long cameralog_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	void __user *user = (void __user *)arg;
	size_t len;
	int val;
	long ret = 0;

	mutex_lock(&camlog_lock);
	switch (cmd) {
	case IOCTL_CMD_LOG_SWITCH:
		debug_level = debug_level <= 0;
		break;
	case IOCTL_CMD_DUMP:
		cameralog_dump_locked();
		break;
	case IOCTL_CMD_SET_DEBUG_LEVEL:
		if (copy_from_user(&val, user, sizeof(val)))
			ret = -EFAULT;
		else
			debug_level = val;
		break;
	case IOCTL_CMD_READ_KFIFO_CNT:
		/* The K90 ABI reports bytes including record metadata. */
		val = kfifo_len(&message_kfifo);
		if (copy_to_user(user, &val, sizeof(val)))
			ret = -EFAULT;
		break;
	case IOCTL_CMD_READ_LAST_MSG:
		len = strlen(last_write.m_camlog_message) + 1;
		if (copy_to_user(user, last_write.m_camlog_message, len))
			ret = -EFAULT;
		break;
	case IOCTL_CMD_SET_DEBUG_ON:
		debug_level = 1;
		break;
	case IOCTL_CMD_SET_DEBUG_OFF:
		debug_level = 0;
		break;
	default:
		ret = -ENOTTY;
	}
	mutex_unlock(&camlog_lock);
	return ret;
}

static __poll_t cameralog_poll(struct file *file, poll_table *wait)
{
	__poll_t mask = 0;

	poll_wait(file, &camlog_wait, wait);
	mutex_lock(&camlog_lock);
	if (!kfifo_is_empty(&message_kfifo))
		mask = EPOLLIN | EPOLLRDNORM;
	mutex_unlock(&camlog_lock);
	return mask;
}

static int cameralog_release(struct inode *inode, struct file *file)
{
	wake_up_interruptible(&camlog_wait);
	return 0;
}

static const struct file_operations cameralog_fops = {
	.owner = THIS_MODULE,
	.read = cameralog_read,
	.write = cameralog_write,
	.poll = cameralog_poll,
	.unlocked_ioctl = cameralog_ioctl,
	.release = cameralog_release,
};

static int __init cameralog_init(void)
{
	struct device *device;
	int ret;

	ret = kfifo_alloc(&message_kfifo, KFIFO_COUNT * sizeof(input), GFP_KERNEL);
	if (ret)
		return ret;
	camlog_major = register_chrdev(0, CAMLOG_DEV_NAME, &cameralog_fops);
	if (camlog_major < 0) {
		ret = camlog_major;
		goto free_fifo;
	}
	camlog_class = class_create(CAMLOG_DEV_NAME);
	if (IS_ERR(camlog_class)) {
		ret = PTR_ERR(camlog_class);
		goto unregister;
	}
	device = device_create(camlog_class, NULL, MKDEV(camlog_major, 0), NULL,
			       CAMLOG_DEV_NAME);
	if (!IS_ERR(device))
		return 0;
	ret = PTR_ERR(device);
	class_destroy(camlog_class);
unregister:
	unregister_chrdev(camlog_major, CAMLOG_DEV_NAME);
free_fifo:
	kfifo_free(&message_kfifo);
	return ret;
}
module_init(cameralog_init);

static void __exit cameralog_exit(void)
{
	device_destroy(camlog_class, MKDEV(camlog_major, 0));
	class_destroy(camlog_class);
	unregister_chrdev(camlog_major, CAMLOG_DEV_NAME);
	kfifo_free(&message_kfifo);
}
module_exit(cameralog_exit);

MODULE_DESCRIPTION("camera log device driver");
MODULE_LICENSE("GPL v2");
