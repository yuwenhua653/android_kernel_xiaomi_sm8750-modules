// SPDX-License-Identifier: GPL-2.0-only
/* On-demand counters. Do not reveal file descriptors or kernel addresses. */
#include <linux/dma-buf.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/swap.h>

static uint initrd_size;
module_param(initrd_size, uint, 0400);
static struct proc_dir_entry *dir;

struct dma_totals {
	u64 bytes;
	unsigned long buffers;
};

static int count_dma(const struct dma_buf *buf, void *data)
{
	struct dma_totals *total = data;

	total->buffers++;
	return check_add_overflow(total->bytes, (u64)buf->size, &total->bytes) ?
		-EOVERFLOW : 0;
}

static int show_memory(struct seq_file *m, void *data)
{
	struct dma_totals total = {};
	struct sysinfo mem = {};
	int ret;

	si_meminfo(&mem);
	si_swapinfo(&mem);
	ret = dma_buf_get_each(count_dma, &total);
	if (ret)
		return ret;
	seq_printf(m, "total_pages %lu\nfree_pages %lu\nfree_swap_pages %lu\n",
		   mem.totalram, mem.freeram, mem.freeswap);
	seq_printf(m, "dma_buf_count %lu\ndma_buf_bytes %llu\ninitrd_size %u\n",
		   total.buffers, total.bytes, initrd_size);
	return 0;
}

static int __init debug_ext_init(void)
{
	dir = proc_mkdir("debug_ext", NULL);
	if (!dir)
		return -ENOMEM;
	if (!proc_create_single("memory", 0400, dir, show_memory)) {
		proc_remove(dir);
		return -ENOMEM;
	}
	return 0;
}

static void __exit debug_ext_exit(void)
{
	proc_remove(dir);
}

module_init(debug_ext_init);
module_exit(debug_ext_exit);
MODULE_IMPORT_NS(MINIDUMP);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Annibale read-only memory diagnostics");
