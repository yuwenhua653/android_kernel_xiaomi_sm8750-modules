// SPDX-License-Identifier: GPL-2.0-only
/* Android per-UID TCP policy. No global change to the default algorithm. */
#include <linux/capability.h>
#include <linux/fs.h>
#include <linux/proc_fs.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/uaccess.h>
#include "mibbr_internal.h"

#define BBR_UID_MAX 30

struct uid_config {
	char text[256];
	u32 uids[BBR_UID_MAX];
	u32 count;
};

static struct uid_config config = { .text = "clear\n" };
static DEFINE_SPINLOCK(config_lock);
static struct proc_dir_entry *bbr_dir;

bool is_mibbr_white_app(u32 uid)
{
	u32 i;
	bool selected = false;

	if (!READ_ONCE(config.count))
		return false;
	spin_lock_bh(&config_lock);
	for (i = 0; i < config.count; i++) {
		if (config.uids[i] == uid) {
			selected = true;
			break;
		}
	}
	spin_unlock_bh(&config_lock);
	return selected;
}

static ssize_t bbr_file_read(struct file *file, char __user *buf, size_t count,
			     loff_t *ppos)
{
	char text[sizeof(config.text)];

	spin_lock_bh(&config_lock);
	memcpy(text, config.text, sizeof(text));
	spin_unlock_bh(&config_lock);
	return simple_read_from_buffer(buf, count, ppos, text, strlen(text));
}

static ssize_t bbr_file_write(struct file *file, const char __user *buf,
			      size_t count, loff_t *ppos)
{
	struct uid_config next = {};
	char input[sizeof(next.text)], *cursor, *token;
	u32 uid;

	if (!capable(CAP_NET_ADMIN))
		return -EPERM;
	if (!count || count >= sizeof(input))
		return -EINVAL;
	if (copy_from_user(input, buf, count))
		return -EFAULT;
	if (memchr(input, 0, count))
		return -EINVAL;
	input[count] = 0;
	memcpy(next.text, input, count);
	cursor = strim(input);
	if (strcmp(cursor, "clear")) {
		while ((token = strsep(&cursor, ","))) {
			if (next.count == BBR_UID_MAX)
				return -E2BIG;
			if (kstrtou32(strim(token), 10, &uid) || uid > INT_MAX)
				return -EINVAL;
			next.uids[next.count++] = uid;
		}
	}

	/* Publish only finished lists. Packet callbacks never touch user memory. */
	spin_lock_bh(&config_lock);
	memcpy(config.text, next.text, sizeof(next.text));
	memcpy(config.uids, next.uids, sizeof(next.uids));
	WRITE_ONCE(config.count, next.count);
	spin_unlock_bh(&config_lock);
	return count;
}

static const struct proc_ops bbr_fops = {
	.proc_read = bbr_file_read,
	.proc_write = bbr_file_write,
};

int bbr_config_init(void)
{
	bbr_dir = proc_mkdir("mibbr", NULL);
	if (!bbr_dir)
		return -ENOMEM;
	if (!proc_create_data("config", 0600, bbr_dir, &bbr_fops, NULL)) {
		proc_remove(bbr_dir);
		return -ENOMEM;
	}
	return 0;
}

void mibbr_config_exit(void)
{
	proc_remove(bbr_dir);
}
