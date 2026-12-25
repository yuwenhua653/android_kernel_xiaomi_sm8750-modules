// SPDX-License-Identifier: GPL-2.0-only
/* Measure launch read locality without keeping paths, tasks or mappings. */
#include <linux/fs.h>
#include <linux/hash.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <trace/hooks/mm.h>

static bool lb_only_collect = true;
module_param(lb_only_collect, bool, 0400);
static unsigned int uid_filter = UINT_MAX;
module_param(uid_filter, uint, 0400);

struct region {
	u64 ino;
	dev_t dev;
	pgoff_t page;
	unsigned int uid;
	bool valid;
};

static struct region recent[256];
static DEFINE_SPINLOCK(history_lock);
static atomic64_t requests, bytes, mappings, async_ra, repeat, sequential;
static struct proc_dir_entry *entry;

static bool selected(void)
{
	return uid_filter != UINT_MAX && uid_eq(current_uid(), KUIDT_INIT(uid_filter));
}

static void read_file(void *unused, struct file *file, loff_t pos, size_t size)
{
	struct inode *inode;
	struct region *last;
	pgoff_t page;
	unsigned long flags;

	if (!selected() || !file || pos < 0 || !size)
		return;
	inode = file_inode(file);
	if (!S_ISREG(inode->i_mode))
		return;
	page = pos >> PAGE_SHIFT;
	last = &recent[hash_64(inode->i_ino ^ (u64)inode->i_sb->s_dev, 8)];
	atomic64_inc(&requests);
	atomic64_add(size, &bytes);
	spin_lock_irqsave(&history_lock, flags);
	if (last->valid && last->ino == inode->i_ino &&
	    last->dev == inode->i_sb->s_dev && last->uid == uid_filter) {
		if (page == last->page)
			atomic64_inc(&repeat);
		else if (page > last->page && page - last->page == 1)
			atomic64_inc(&sequential);
	}
	*last = (struct region){ inode->i_ino, inode->i_sb->s_dev,
				((u64)pos + size - 1) >> PAGE_SHIFT, uid_filter, true };
	spin_unlock_irqrestore(&history_lock, flags);
}

static void map_pages(void *unused, struct file *file, pgoff_t start,
		      pgoff_t end, vm_fault_t result)
{
	if (selected() && end >= start && !(result & VM_FAULT_ERROR))
		atomic64_inc(&mappings);
}

static void readahead(void *unused, struct vm_fault *vmf, struct folio *folio,
		      bool *skip)
{
	if (selected())
		atomic64_inc(&async_ra);
}

static int show(struct seq_file *m, void *data)
{
	seq_printf(m, "requests %lld\nbytes_requested %lld\nmap_ranges %lld\n",
		   atomic64_read(&requests), atomic64_read(&bytes), atomic64_read(&mappings));
	seq_printf(m, "async_ra %lld\nsame_page %lld\nnext_page %lld\n",
		   atomic64_read(&async_ra), atomic64_read(&repeat), atomic64_read(&sequential));
	return 0;
}

static int __init lb_init(void)
{
	int rc;

	if (!lb_only_collect)
		return -EOPNOTSUPP;
	if (uid_filter == UINT_MAX)
		return -EINVAL;
	rc = register_trace_android_vh_filemap_read(read_file, NULL);
	if (rc)
		return rc;
	rc = register_trace_android_vh_filemap_map_pages_range(map_pages, NULL);
	if (rc)
		goto read;
	rc = register_trace_android_vh_do_async_mmap_readahead(readahead, NULL);
	if (rc)
		goto map;
	entry = proc_create_single("lb_io", 0400, NULL, show);
	if (entry)
		return 0;
	rc = -ENOMEM;
	unregister_trace_android_vh_do_async_mmap_readahead(readahead, NULL);
map:
	unregister_trace_android_vh_filemap_map_pages_range(map_pages, NULL);
read:
	unregister_trace_android_vh_filemap_read(read_file, NULL);
	tracepoint_synchronize_unregister();
	return rc;
}

static void __exit lb_exit(void)
{
	proc_remove(entry);
	unregister_trace_android_vh_do_async_mmap_readahead(readahead, NULL);
	unregister_trace_android_vh_filemap_map_pages_range(map_pages, NULL);
	unregister_trace_android_vh_filemap_read(read_file, NULL);
	tracepoint_synchronize_unregister();
}

module_init(lb_init);
module_exit(lb_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale launch locality collector (no swap-in or pinning)");
