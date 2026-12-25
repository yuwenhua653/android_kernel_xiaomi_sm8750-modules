// SPDX-License-Identifier: GPL-2.0-only
/*
 * Port of Xiaomi Performance_UnfairMem (huzhongyang), bixi-v-oss.
 * The K90 userspace ABI has five scene TIDs plus SurfaceFlinger.
 */
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/pid.h>
#include <linux/proc_fs.h>
#include <linux/sched.h>
#include <linux/seq_file.h>
#include <linux/seqlock.h>
#include <linux/uaccess.h>
#include <trace/hooks/mm.h>
#include <trace/hooks/vmscan.h>

enum boost_scene {
	UNDEFINED,
	APP_START_EXIT,
	APP_UX,
};

#define MAX_TIDS 5

struct boost_config {
	int scene;
	pid_t tids[MAX_TIDS + 1];
	struct pid *tasks[MAX_TIDS];
};

static struct proc_dir_entry *mimem_rootdir;
static DEFINE_SEQLOCK(scene_lock);
static struct boost_config config;
static pid_t sf_pid;
static struct pid *surfaceflinger;

/* A writer publishes the whole TID set in a single operation. */
static bool boosted_task(void)
{
	unsigned int seq;
	bool found;
	int i;

	if (likely(READ_ONCE(config.scene) != APP_START_EXIT))
		return false;
	do {
		seq = read_seqbegin(&scene_lock);
		found = false;
		if (config.scene == APP_START_EXIT) {
			struct pid *pid = task_pid(current);

			found = surfaceflinger && surfaceflinger == pid;
			for (i = 0; !found && i < MAX_TIDS; i++) {
				if (config.tasks[i] && config.tasks[i] == pid) {
					found = true;
					break;
				}
			}
		}
	} while (read_seqretry(&scene_lock, seq));
	return found;
}

static void mi_get_page_wmark_boost(void *data, unsigned int flags, unsigned long *mark)
{
	if (boosted_task())
		*mark -= *mark / 4;
}

static void try_shrink_skip(void *data, gfp_t gfp, int nid, struct mem_cgroup *memcg,
			    int priority, bool *bypass)
{
	/* Preserve the final reclaim attempts even for boosted threads. */
	if (priority > 0 && boosted_task())
		*bypass = true;
}

static int mimem_scene_show(struct seq_file *m, void *v)
{
	struct boost_config snapshot;
	unsigned int seq;
	int i;

	do {
		seq = read_seqbegin(&scene_lock);
		snapshot = config;
	} while (read_seqretry(&scene_lock, seq));
	seq_printf(m, "BOOST_SCENE: %d\n%lu PID Array:\n", snapshot.scene,
		   ARRAY_SIZE(snapshot.tids));
	for (i = 0; i < ARRAY_SIZE(snapshot.tids); i++)
		if (snapshot.tids[i])
			seq_printf(m, "%d ", snapshot.tids[i]);
	seq_putc(m, '\n');
	return 0;
}

static ssize_t mimem_scene_write(struct file *file, const char __user *ubuf,
				 size_t count, loff_t *ppos)
{
	struct boost_config next = {}, old;
	char buf[128], *cursor, *field;
	unsigned long flags;
	int n = -1, val, i;

	if (!count || count >= sizeof(buf))
		return -EINVAL;
	if (copy_from_user(buf, ubuf, count))
		return -EFAULT;
	if (memchr(buf, '\0', count))
		return -EINVAL;
	buf[count] = '\0';
	cursor = strim(buf);
	while ((field = strsep(&cursor, " \t")) != NULL) {
		if (!*field)
			continue;
		if (n >= MAX_TIDS || kstrtoint(field, 10, &val) || val < 0)
			return -EINVAL;
		if (n < 0) {
			if (val > APP_UX)
				return -EINVAL;
			next.scene = val;
		} else {
			next.tids[n] = val;
		}
		n++;
	}
	if (n < 0 || (next.scene == APP_START_EXIT && !n))
		return -EINVAL;
	/* Pin identity without keeping the task alive across a scene. */
	if (next.scene == APP_START_EXIT) {
		for (i = 0; i < n; i++)
			if (next.tids[i])
				next.tasks[i] = find_get_pid(next.tids[i]);
	}
	write_seqlock_irqsave(&scene_lock, flags);
	old = config;
	if (next.scene == APP_START_EXIT)
		next.tids[MAX_TIDS] = sf_pid;
	config = next;
	write_sequnlock_irqrestore(&scene_lock, flags);
	for (i = 0; i < MAX_TIDS; i++)
		put_pid(old.tasks[i]);
	return count;
}

static int mimem_sf_pid_show(struct seq_file *m, void *v)
{
	seq_printf(m, "surfaceflinger PID :\n%d\n", READ_ONCE(sf_pid));
	return 0;
}

static ssize_t mimem_sf_pid_write(struct file *file, const char __user *ubuf,
				  size_t count, loff_t *ppos)
{
	struct pid *old, *next = NULL;
	unsigned long flags;
	char buf[32];
	int pid;

	if (!count || count >= sizeof(buf))
		return -EINVAL;
	if (copy_from_user(buf, ubuf, count))
		return -EFAULT;
	buf[count] = '\0';
	if (memchr(buf, '\0', count) || kstrtoint(strim(buf), 10, &pid) || pid < 0)
		return -EINVAL;
	if (pid) {
		next = find_get_pid(pid);
		if (!next)
			return -ESRCH;
	}
	write_seqlock_irqsave(&scene_lock, flags);
	old = surfaceflinger;
	surfaceflinger = next;
	WRITE_ONCE(sf_pid, pid);
	if (config.scene == APP_START_EXIT)
		config.tids[MAX_TIDS] = pid;
	write_sequnlock_irqrestore(&scene_lock, flags);
	put_pid(old);
	return count;
}

static int mimem_scene_open(struct inode *inode, struct file *file)
{
	return single_open(file, mimem_scene_show, NULL);
}

static int mimem_sf_pid_open(struct inode *inode, struct file *file)
{
	return single_open(file, mimem_sf_pid_show, NULL);
}

static const struct proc_ops scene_tid_ops = {
	.proc_open = mimem_scene_open,
	.proc_read = seq_read,
	.proc_write = mimem_scene_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static const struct proc_ops sf_pid_ops = {
	.proc_open = mimem_sf_pid_open,
	.proc_read = seq_read,
	.proc_write = mimem_sf_pid_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static void remove_scene_interface(void)
{
	int i;

	proc_remove(mimem_rootdir);
	for (i = 0; i < MAX_TIDS; i++)
		put_pid(config.tasks[i]);
	put_pid(surfaceflinger);
}

static int __init unfair_mem_init(void)
{
	int ret;

	mimem_rootdir = proc_mkdir("mi_mem_engine", NULL);
	if (!mimem_rootdir)
		return -ENOMEM;
	if (!proc_create("scene_tid", 0664, mimem_rootdir, &scene_tid_ops) ||
	    !proc_create("sf_pid", 0664, mimem_rootdir, &sf_pid_ops)) {
		ret = -ENOMEM;
		goto remove;
	}
	ret = register_trace_android_vh_get_page_wmark(mi_get_page_wmark_boost, NULL);
	if (ret)
		goto remove;
	ret = register_trace_android_vh_shrink_slab_bypass(try_shrink_skip, NULL);
	if (!ret)
		return 0;
	unregister_trace_android_vh_get_page_wmark(mi_get_page_wmark_boost, NULL);
	tracepoint_synchronize_unregister();
remove:
	remove_scene_interface();
	return ret;
}

static void __exit unfair_mem_exit(void)
{
	unregister_trace_android_vh_shrink_slab_bypass(try_shrink_skip, NULL);
	unregister_trace_android_vh_get_page_wmark(mi_get_page_wmark_boost, NULL);
	tracepoint_synchronize_unregister();
	remove_scene_interface();
}

module_init(unfair_mem_init);
module_exit(unfair_mem_exit);
MODULE_LICENSE("GPL");
MODULE_AUTHOR("huzhongyang");
MODULE_DESCRIPTION("Adjust watermarks for important tasks during app transitions");
