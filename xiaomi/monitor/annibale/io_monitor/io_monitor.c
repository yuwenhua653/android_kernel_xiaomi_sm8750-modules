// SPDX-License-Identifier: GPL-2.0-only
/* Aggregate block, F2FS and UFS statistics for Annibale. */
#include <linux/blk-mq.h>
#include <linux/f2fs_fs.h>
#include <linux/fs.h>
#include <linux/hash.h>
#include <linux/kernel.h>
#include <linux/magic.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/spinlock.h>
#include <linux/timekeeping.h>
#include <linux/uaccess.h>
#include <scsi/scsi_cmnd.h>
#include <ufs/ufshcd.h>

#include <f2fs.h>
#include <node.h>
#include <segment.h>
#include <trace/events/block.h>
#include <trace/events/f2fs.h>
#include <trace/hooks/mm.h>
#include <trace/hooks/ufshcd.h>

enum source_id {
	IO_PROC,
	IO_BLOCK,
	IO_F2FS,
	IO_UFS,
	IO_STAT,
};

enum metric_id {
	IO_BIO_QUEUE, IO_BIO_GETRQ, IO_INSERT, IO_DISPATCH, IO_COMPLETE,
	IO_FSYNC, IO_GC_FG, IO_GC_BG, IO_GC_UNKNOWN, IO_CHECKPOINT, IO_READ, IO_MAP,
	IO_UFS_SEND, IO_UFS_DONE, IO_READ_DONE, IO_WRITE_DONE, IO_METRICS,
};

static const char * const metric_names[] = {
	"bio_queue", "getrq", "insert", "issue", "complete",
	"fsync", "gc_fg", "gc_bg", "gc_unpaired", "checkpoint", "read_request", "map_range",
	"ufs_send", "ufs_complete", "read_complete", "write_complete",
};

struct io_metric {
	u64 events;
	u64 bytes;
	u64 errors;
	u64 timed;
	u64 slow;
	u64 total_ns;
	u64 max_ns;
	u64 dropped;
};

/* The tokens below are compared only. No queued object is dereferenced. */
struct io_pending {
	unsigned long token;
	u64 generation;
	u64 start_ns;
	enum metric_id id;
	u32 epoch;
};

#define IO_SLOT_BITS 9
#define IO_WAYS 4
#define IO_MAX_MS 3600000U

static struct io_pending pending[1 << IO_SLOT_BITS][IO_WAYS];
static struct io_metric metrics[IO_METRICS];
static u32 epoch[] = { [IO_BLOCK] = 1, [IO_F2FS] = 1 };
static u64 ufs_since_ns;
static DEFINE_SPINLOCK(stats_lock);
static DEFINE_MUTEX(control_lock);
static bool ready;
static bool enabled;
static bool switches[] = { true, true, true, true, true };
static unsigned int limits_ms[IO_METRICS] = {
	[IO_COMPLETE] = 5,
	[IO_FSYNC] = 2000,
	[IO_GC_FG] = 30000,
	[IO_CHECKPOINT] = 4000,
	[IO_UFS_DONE] = 10,
};

/* Invalidate timers in constant time when tracing is reset or suspended. */
static void io_invalidate(enum source_id source)
{
	if (source == IO_UFS) {
		ufs_since_ns = ktime_get_ns();
		return;
	}
	if (source != IO_BLOCK && source != IO_F2FS)
		return;
	if (++epoch[source] == 0) {
		memset(pending, 0, sizeof(pending));
		epoch[source] = 1;
	}
}

static void io_invalidate_all(void)
{
	io_invalidate(IO_BLOCK);
	io_invalidate(IO_F2FS);
	io_invalidate(IO_UFS);
}

static u32 io_epoch(enum metric_id id)
{
	return epoch[id == IO_COMPLETE ? IO_BLOCK : IO_F2FS];
}

static void io_switch(bool *target, bool value)
{
	unsigned long flags;

	spin_lock_irqsave(&stats_lock, flags);
	if (*target != value) {
		WRITE_ONCE(*target, value);
		/* Never pair a completion with a start from a disabled interval. */
		io_invalidate(target - switches);
	}
	spin_unlock_irqrestore(&stats_lock, flags);
}

static int io_param_set(const char *str, const struct kernel_param *kp)
{
	bool value;
	int err = str ? kstrtobool(str, &value) : 0;

	if (!err)
		io_switch(kp->arg, str ? value : true);
	return err;
}

static int io_param_get(char *buf, const struct kernel_param *kp)
{
	bool *value = kp->arg;

	return scnprintf(buf, PAGE_SIZE, "%c\n", READ_ONCE(*value) ? 'Y' : 'N');
}

static const struct kernel_param_ops io_param_ops = {
	.flags = KERNEL_PARAM_OPS_FL_NOARG,
	.set = io_param_set,
	.get = io_param_get,
};

#define IO_PARAMETER(name, index, description)				\
	module_param_cb(name, &io_param_ops, &switches[index], 0644);	\
	__MODULE_PARM_TYPE(name, "bool");				\
	MODULE_PARM_DESC(name, description)

IO_PARAMETER(proc_show_enabled, IO_PROC, "Allow reading aggregate statistics");
IO_PARAMETER(block_monitor_enabled, IO_BLOCK, "Monitor block requests");
IO_PARAMETER(f2fs_monitor_enabled, IO_F2FS, "Monitor F2FS operations");
IO_PARAMETER(ufs_monitor_enabled, IO_UFS, "Monitor UFS commands");
IO_PARAMETER(iostat_enabled, IO_STAT, "Count completed read and write bytes");

static bool io_active(enum source_id source)
{
	return READ_ONCE(enabled) && READ_ONCE(switches[source]);
}

static void io_event(enum metric_id id, u64 bytes, bool error)
{
	struct io_metric *m = &metrics[id];

	m->events++;
	m->bytes += bytes;
	m->errors += error;
}

static void io_latency(enum metric_id id, u64 start, u64 end)
{
	struct io_metric *m = &metrics[id];
	u64 ns;

	if (end < start) {
		m->dropped++;
		return;
	}
	ns = end - start;
	m->timed++;
	m->total_ns += ns;
	m->max_ns = max(m->max_ns, ns);
	if (limits_ms[id] && ns >= (u64)limits_ms[id] * NSEC_PER_MSEC)
		m->slow++;
}

/* Four exact matches per bucket. On overflow, discard the oldest start. */
static void io_start(enum metric_id id, unsigned long token, u64 generation, u64 now)
{
	struct io_pending *set = pending[hash_long(token ^ generation, IO_SLOT_BITS)];
	struct io_pending *slot = NULL;
	int i;

	for (i = 0; i < IO_WAYS; i++) {
		if (set[i].token == token && set[i].generation == generation &&
		    set[i].id == id) {
			slot = &set[i];
			break;
		}
		if (!set[i].token || set[i].epoch != io_epoch(set[i].id))
			slot = &set[i];
		else if (!slot || (slot->token && slot->epoch == io_epoch(slot->id) &&
				   set[i].start_ns < slot->start_ns))
			slot = &set[i];
	}
	if (slot->token && slot->epoch == io_epoch(slot->id))
		metrics[slot->id].dropped++;
	*slot = (struct io_pending){ token, generation, now, id, io_epoch(id) };
}

static void io_finish(enum metric_id id, unsigned long token, u64 generation, u64 now)
{
	struct io_pending *set = pending[hash_long(token ^ generation, IO_SLOT_BITS)];
	int i;

	for (i = 0; i < IO_WAYS; i++) {
		if (set[i].token != token || set[i].generation != generation ||
		    set[i].id != id || set[i].epoch != io_epoch(id))
			continue;
		io_latency(id, set[i].start_ns, now);
		memset(&set[i], 0, sizeof(set[i]));
		return;
	}
	metrics[id].dropped++;
}

static void io_count(enum source_id source, enum metric_id id, u64 bytes, bool error)
{
	unsigned long flags;

	if (!io_active(source))
		return;
	spin_lock_irqsave(&stats_lock, flags);
	if (io_active(source))
		io_event(id, bytes, error);
	spin_unlock_irqrestore(&stats_lock, flags);
}

static void io_queue(void *data, struct bio *bio)
{
	io_count(IO_BLOCK, IO_BIO_QUEUE, bio->bi_iter.bi_size, false);
}

static void io_getrq(void *data, struct bio *bio)
{
	io_count(IO_BLOCK, IO_BIO_GETRQ, bio->bi_iter.bi_size, false);
}

static void io_insert(void *data, struct request *rq)
{
	io_count(IO_BLOCK, IO_INSERT, blk_rq_bytes(rq), false);
}

static void io_issue(void *data, struct request *rq)
{
	unsigned long flags;

	if (!io_active(IO_BLOCK))
		return;
	spin_lock_irqsave(&stats_lock, flags);
	if (io_active(IO_BLOCK)) {
		io_event(IO_DISPATCH, blk_rq_bytes(rq), false);
		io_start(IO_COMPLETE, (unsigned long)rq, rq->start_time_ns, ktime_get_ns());
	}
	spin_unlock_irqrestore(&stats_lock, flags);
}

static void io_complete(void *data, struct request *rq, blk_status_t status,
			unsigned int bytes)
{
	unsigned long flags;

	spin_lock_irqsave(&stats_lock, flags);
	if (io_active(IO_STAT)) {
		if (req_op(rq) == REQ_OP_READ)
			io_event(IO_READ_DONE, bytes, status != BLK_STS_OK);
		else if (req_op(rq) == REQ_OP_WRITE)
			io_event(IO_WRITE_DONE, bytes, status != BLK_STS_OK);
	}
	if (io_active(IO_BLOCK)) {
		io_event(IO_COMPLETE, bytes, status != BLK_STS_OK);
		/* The trace fires before blk_update_request consumes the bytes. */
		if (bytes >= blk_rq_bytes(rq))
			io_finish(IO_COMPLETE, (unsigned long)rq, rq->start_time_ns,
				  ktime_get_ns());
	}
	spin_unlock_irqrestore(&stats_lock, flags);
}

static void io_fs_sample(enum metric_id id, const void *owner, bool begin, bool error)
{
	unsigned long flags;
	unsigned long token = (unsigned long)owner;
	u64 generation = (unsigned long)current;

	if (!io_active(IO_F2FS))
		return;
	spin_lock_irqsave(&stats_lock, flags);
	if (io_active(IO_F2FS)) {
		if (begin) {
			io_start(id, token, generation, ktime_get_ns());
		} else {
			io_event(id, 0, error);
			io_finish(id, token, generation, ktime_get_ns());
		}
	}
	spin_unlock_irqrestore(&stats_lock, flags);
}

static void io_sync_begin(void *data, struct inode *inode)
{
	io_fs_sample(IO_FSYNC, inode, true, false);
}

static void io_sync_end(void *data, struct inode *inode, int reason, int datasync, int ret)
{
	io_fs_sample(IO_FSYNC, inode, false, ret != 0);
}

static void io_checkpoint(void *data, struct super_block *sb, int reason, const char *msg)
{
	if (!io_active(IO_F2FS))
		return;
	if (!strcmp(msg, "start block_ops"))
		io_fs_sample(IO_CHECKPOINT, sb, true, false);
	else if (!strcmp(msg, "finish checkpoint"))
		io_fs_sample(IO_CHECKPOINT, sb, false, false);
}

static void io_gc_begin(void *data, struct super_block *sb, int type, bool no_bg,
			unsigned int sections, long long nodes, long long dentries,
			long long meta, unsigned int secs, unsigned int segs,
			int reserved, unsigned int prefree)
{
	io_fs_sample(type == FG_GC ? IO_GC_FG : IO_GC_BG, sb, true, false);
}

static void io_gc_end(void *data, struct super_block *sb, int ret, int freed_segs,
		      int freed_secs, long long nodes, long long dentries,
		      long long meta, unsigned int secs, unsigned int segs,
		      int reserved, unsigned int prefree)
{
	unsigned long flags, token = (unsigned long)sb;
	u64 generation = (unsigned long)current;
	struct io_pending *set = pending[hash_long(token ^ generation, IO_SLOT_BITS)];
	int i;

	if (!io_active(IO_F2FS))
		return;
	spin_lock_irqsave(&stats_lock, flags);
	if (!io_active(IO_F2FS))
		goto out;
	for (i = 0; i < IO_WAYS; i++) {
		if (set[i].token != token || set[i].generation != generation ||
		    set[i].epoch != epoch[IO_F2FS] ||
		    (set[i].id != IO_GC_FG && set[i].id != IO_GC_BG))
			continue;
		io_event(set[i].id, 0, ret != 0);
		io_finish(set[i].id, token, generation, ktime_get_ns());
		goto out;
	}
	/* The end trace has no GC type. Avoid assigning unmatched events. */
	metrics[IO_GC_UNKNOWN].dropped++;
out:
	spin_unlock_irqrestore(&stats_lock, flags);
}

static void io_read_request(void *data, struct file *file, loff_t offset, size_t bytes)
{
	if (io_active(IO_F2FS) && file_inode(file)->i_sb->s_magic == F2FS_SUPER_MAGIC)
		io_count(IO_F2FS, IO_READ, bytes, false);
}

static void io_map_range(void *data, struct file *file, pgoff_t first, pgoff_t last,
			 vm_fault_t result)
{
	if (io_active(IO_F2FS) && file_inode(file)->i_sb->s_magic == F2FS_SUPER_MAGIC &&
	    last >= first && last - first < (U64_MAX >> PAGE_SHIFT))
		io_count(IO_F2FS, IO_MAP, ((u64)(last - first) + 1) << PAGE_SHIFT,
			 result & VM_FAULT_ERROR);
}

static void io_ufs_send(void *data, struct ufs_hba *hba, struct ufshcd_lrb *lrb)
{
	if (io_active(IO_UFS) && lrb->cmd)
		io_count(IO_UFS, IO_UFS_SEND, scsi_bufflen(lrb->cmd), false);
}

static void io_ufs_done(void *data, struct ufs_hba *hba, struct ufshcd_lrb *lrb)
{
	unsigned long flags;

	if (!io_active(IO_UFS) || !lrb->cmd)
		return;
	spin_lock_irqsave(&stats_lock, flags);
	if (io_active(IO_UFS) && ktime_to_ns(lrb->issue_time_stamp) >= ufs_since_ns) {
		io_event(IO_UFS_DONE, scsi_bufflen(lrb->cmd), false);
		io_latency(IO_UFS_DONE, ktime_to_ns(lrb->issue_time_stamp),
			   ktime_to_ns(lrb->compl_time_stamp));
	}
	spin_unlock_irqrestore(&stats_lock, flags);
}

/* Keep compiler checks for each trace event's real callback type. */
#define IO_WRAPPERS(name, fn)						\
	static int attach_##name(void)					\
	{								\
		return register_trace_##name(fn, NULL);			\
	}								\
	static void detach_##name(void)					\
	{								\
		unregister_trace_##name(fn, NULL);			\
	}

IO_WRAPPERS(block_bio_queue, io_queue)
IO_WRAPPERS(block_getrq, io_getrq)
IO_WRAPPERS(block_rq_insert, io_insert)
IO_WRAPPERS(block_rq_issue, io_issue)
IO_WRAPPERS(block_rq_complete, io_complete)
IO_WRAPPERS(f2fs_sync_file_enter, io_sync_begin)
IO_WRAPPERS(f2fs_sync_file_exit, io_sync_end)
IO_WRAPPERS(f2fs_write_checkpoint, io_checkpoint)
IO_WRAPPERS(f2fs_gc_begin, io_gc_begin)
IO_WRAPPERS(f2fs_gc_end, io_gc_end)
IO_WRAPPERS(android_vh_filemap_read, io_read_request)
IO_WRAPPERS(android_vh_filemap_map_pages, io_map_range)
IO_WRAPPERS(android_vh_ufs_send_command, io_ufs_send)
IO_WRAPPERS(android_vh_ufs_compl_command, io_ufs_done)

struct io_hook {
	int (*attach)(void);
	void (*detach)(void);
};

#define IO_ENTRY(name) { attach_##name, detach_##name }

static const struct io_hook hooks[] = {
	IO_ENTRY(block_bio_queue),
	IO_ENTRY(block_getrq),
	IO_ENTRY(block_rq_insert),
	IO_ENTRY(block_rq_issue),
	IO_ENTRY(block_rq_complete),
	IO_ENTRY(f2fs_sync_file_enter),
	IO_ENTRY(f2fs_sync_file_exit),
	IO_ENTRY(f2fs_write_checkpoint),
	IO_ENTRY(f2fs_gc_begin),
	IO_ENTRY(f2fs_gc_end),
	IO_ENTRY(android_vh_filemap_read),
	IO_ENTRY(android_vh_filemap_map_pages),
	IO_ENTRY(android_vh_ufs_send_command),
	IO_ENTRY(android_vh_ufs_compl_command),
};

static void io_detach(unsigned int attached)
{
	while (attached)
		hooks[--attached].detach();
	tracepoint_synchronize_unregister();
}

/* The caller serializes attachment, rollback and unload with control_lock. */
static int io_control(bool on)
{
	unsigned int i;
	unsigned long flags;
	int err;

	if (enabled == on)
		return 0;
	if (on) {
		for (i = 0; i < ARRAY_SIZE(hooks); i++) {
			err = hooks[i].attach();
			if (err) {
				io_detach(i);
				return err;
			}
		}
	}

	spin_lock_irqsave(&stats_lock, flags);
	WRITE_ONCE(enabled, on);
	io_invalidate_all();
	spin_unlock_irqrestore(&stats_lock, flags);
	if (!on)
		io_detach(ARRAY_SIZE(hooks));
	return 0;
}

enum io_control_type {
	IO_ENABLE, IO_RESET, IO_SWITCH, IO_LIMIT, IO_SUMMARY,
};

struct io_node {
	const char *name;
	enum source_id group;
	enum io_control_type type;
	int first;
	int last;
};

static const struct io_node entries[] = {
	{ "enable", IO_PROC, IO_ENABLE },
	{ "reset_stat", IO_PROC, IO_RESET },
	{ "block_enabled", IO_BLOCK, IO_SWITCH },
	{ "block_thresh", IO_BLOCK, IO_LIMIT, IO_COMPLETE },
	{ "block_info", IO_BLOCK, IO_SUMMARY, IO_BIO_QUEUE, IO_COMPLETE },
	{ "f2fs_enabled", IO_F2FS, IO_SWITCH },
	{ "fsync_thresh", IO_F2FS, IO_LIMIT, IO_FSYNC },
	{ "gc_fg_thresh", IO_F2FS, IO_LIMIT, IO_GC_FG },
	{ "cp_thresh", IO_F2FS, IO_LIMIT, IO_CHECKPOINT },
	{ "f2fs_fsync_info", IO_F2FS, IO_SUMMARY, IO_FSYNC, IO_FSYNC },
	{ "f2fs_gc_info", IO_F2FS, IO_SUMMARY, IO_GC_FG, IO_GC_UNKNOWN },
	{ "f2fs_cp_info", IO_F2FS, IO_SUMMARY, IO_CHECKPOINT, IO_CHECKPOINT },
	{ "f2fs_read_info", IO_F2FS, IO_SUMMARY, IO_READ, IO_MAP },
	{ "ufs_enabled", IO_UFS, IO_SWITCH },
	{ "ufs_thresh", IO_UFS, IO_LIMIT, IO_UFS_DONE },
	{ "ufs_info", IO_UFS, IO_SUMMARY, IO_UFS_SEND, IO_UFS_DONE },
	{ "iostat_enabled", IO_STAT, IO_SWITCH },
	{ "iostat_info", IO_STAT, IO_SUMMARY, IO_READ_DONE, IO_WRITE_DONE },
};

static int io_summary(struct seq_file *m, int first, int last)
{
	struct io_metric snapshot[IO_METRICS];
	unsigned long flags;
	int i;

	if (!READ_ONCE(switches[IO_PROC]))
		return -EACCES;

	spin_lock_irqsave(&stats_lock, flags);
	memcpy(snapshot, metrics, sizeof(snapshot));
	spin_unlock_irqrestore(&stats_lock, flags);

	seq_puts(m, "metric events bytes errors timed slow total_ns max_ns dropped\n");
	for (i = first; i <= last; i++) {
		const struct io_metric *s = &snapshot[i];

		seq_printf(m, "%s %llu %llu %llu %llu %llu %llu %llu %llu\n",
			   metric_names[i], s->events, s->bytes, s->errors, s->timed,
			   s->slow, s->total_ns, s->max_ns, s->dropped);
	}
	return 0;
}

static int io_show(struct seq_file *m, void *unused)
{
	const struct io_node *entry = m->private;

	if (!entry)
		return io_summary(m, 0, IO_METRICS - 1);

	switch (entry->type) {
	case IO_ENABLE:
		seq_printf(m, "%d\n", READ_ONCE(enabled));
		break;
	case IO_RESET:
		break;
	case IO_SWITCH:
		seq_printf(m, "%d\n", READ_ONCE(switches[entry->group]));
		break;
	case IO_LIMIT:
		seq_printf(m, "%u\n", READ_ONCE(limits_ms[entry->first]));
		break;
	case IO_SUMMARY:
		return io_summary(m, entry->first, entry->last);
	}
	return 0;
}

static int io_open_proc(struct inode *inode, struct file *file)
{
	return single_open(file, io_show, pde_data(inode));
}

static int io_apply(const struct io_node *entry, unsigned int value)
{
	unsigned long flags;

	switch (entry->type) {
	case IO_ENABLE:
		if (value > 1)
			return -EINVAL;
		return io_control(value);
	case IO_RESET:
		if (value != 1)
			return -EINVAL;
		spin_lock_irqsave(&stats_lock, flags);
		memset(metrics, 0, sizeof(metrics));
		io_invalidate_all();
		spin_unlock_irqrestore(&stats_lock, flags);
		return 0;
	case IO_SWITCH:
		if (value > 1)
			return -EINVAL;
		io_switch(&switches[entry->group], value);
		return 0;
	case IO_LIMIT:
		if (value > IO_MAX_MS)
			return -ERANGE;
		spin_lock_irqsave(&stats_lock, flags);
		WRITE_ONCE(limits_ms[entry->first], value);
		spin_unlock_irqrestore(&stats_lock, flags);
		return 0;
	default:
		return -EPERM;
	}
}

static ssize_t io_write(struct file *file, const char __user *buf,
			size_t count, loff_t *pos)
{
	const struct io_node *entry = pde_data(file_inode(file));
	char text[17];
	unsigned int value;
	int err;

	if (!count || count >= sizeof(text))
		return -EINVAL;
	if (copy_from_user(text, buf, count))
		return -EFAULT;
	if (memchr(text, '\0', count))
		return -EINVAL;
	text[count] = '\0';
	err = kstrtouint(text, 10, &value);
	if (err)
		return err;
	mutex_lock(&control_lock);
	err = ready ? io_apply(entry, value) : -ENODEV;
	mutex_unlock(&control_lock);
	if (err)
		return err;
	return count;
}

static const struct proc_ops io_proc_ops = {
	.proc_open = io_open_proc,
	.proc_read = seq_read,
	.proc_write = io_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static int io_open_dev(struct inode *inode, struct file *file)
{
	return single_open(file, io_show, NULL);
}

static const struct file_operations io_fops = {
	.owner = THIS_MODULE,
	.open = io_open_dev,
	.read = seq_read,
	.llseek = seq_lseek,
	.release = single_release,
};

static struct miscdevice io_device = {
	.minor = MISC_DYNAMIC_MINOR,
	.name = "io_monitor",
	.fops = &io_fops,
	.mode = 0400,
};

static struct proc_dir_entry *io_root;

static int __init io_monitor_init(void)
{
	static const char * const names[] = { "io_monitor", "block", "f2fs", "ufs", "iostat" };
	struct proc_dir_entry *dirs[ARRAY_SIZE(names)];
	unsigned int i;
	int err = -ENOMEM;

	io_root = proc_mkdir(names[0], NULL);
	if (!io_root)
		return -ENOMEM;
	dirs[0] = io_root;
	for (i = 1; i < ARRAY_SIZE(dirs); i++) {
		dirs[i] = proc_mkdir(names[i], io_root);
		if (!dirs[i])
			goto rollback;
	}
	for (i = 0; i < ARRAY_SIZE(entries); i++) {
		const struct io_node *entry = &entries[i];
		umode_t mode = entry->type == IO_SUMMARY ? 0400 : 0600;

		if (!proc_create_data(entry->name, mode, dirs[entry->group], &io_proc_ops,
				      (void *)entry))
			goto rollback;
	}
	err = misc_register(&io_device);
	if (err)
		goto rollback;
	mutex_lock(&control_lock);
	ready = true;
	mutex_unlock(&control_lock);
	return 0;

rollback:
	proc_remove(io_root);
	return err;
}

static void __exit io_monitor_exit(void)
{
	mutex_lock(&control_lock);
	ready = false;
	io_control(false);
	mutex_unlock(&control_lock);
	misc_deregister(&io_device);
	proc_remove(io_root);
}

module_init(io_monitor_init);
module_exit(io_monitor_exit);
MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("Annibale aggregate I/O latency and traffic monitor");
