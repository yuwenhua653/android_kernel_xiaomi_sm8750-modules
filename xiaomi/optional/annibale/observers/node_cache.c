// SPDX-License-Identifier: GPL-2.0-only
/*
 * Shadow cache for F2FS node pages. Never populate the page cache from a
 * snapshot: the filemap lookup hook does not provide a node generation or
 * guarantee that the current caller owns the lock. Compare contents only
 * on the next locked reclaim. A tag match on lookup is not a data hit.
 */
#include <linux/fs.h>
#include <linux/highmem.h>
#include <linux/lz4.h>
#include <linux/magic.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/zsmalloc.h>
#include <trace/hooks/mm.h>
#include <trace/hooks/vmscan.h>

struct sample {
	dev_t dev;
	pgoff_t index;
	unsigned long handle;
	int len;
	long long epoch;
};

static struct sample cache[128];
static struct zs_pool *pool;
static atomic_t busy = ATOMIC_INIT(0);
static char *scratch, *compressed, *previous;
static struct proc_dir_entry *entry;
static atomic64_t epoch, skipped, skipped_failures;
static atomic64_t saved, lookups, identical, changed, errors, invalidated;
static bool shadow;
module_param(shadow, bool, 0400);

static bool is_node(struct address_space *map, struct folio *f)
{
	struct inode *inode;

	if (!map || !f || folio_test_swapcache(f) || folio_test_anon(f) ||
	    folio_test_large(f))
		return false;
	inode = map->host;
	return inode && inode->i_ino == 1 && inode->i_sb->s_magic == F2FS_SUPER_MAGIC;
}

/* No waiting in the reclaim path. Serialization includes the scratch area. */
static struct sample *acquire(struct address_space *map, pgoff_t index)
{
	if (atomic_cmpxchg_acquire(&busy, 0, 1))
		return NULL;
	return &cache[(map->host->i_sb->s_dev ^ index) % ARRAY_SIZE(cache)];
}

static bool matches(struct sample *s, struct address_space *map, pgoff_t index)
{
	return s->handle && s->epoch == atomic64_read(&epoch) &&
	       s->index == index && s->dev == map->host->i_sb->s_dev;
}

static void discard(struct sample *s)
{
	void *p;

	if (!s->handle)
		return;
	p = zs_map_object(pool, s->handle, ZS_MM_WO);
	memzero_explicit(p, s->len);
	zs_unmap_object(pool, s->handle);
	zs_free(pool, s->handle);
	s->handle = 0;
}

static void remember(void *ctx, struct address_space *map, struct folio *f,
		     bool reclaimed)
{
	struct sample *s;
	void *p, *data;
	unsigned long handle;
	long long generation;
	int len;

	if (!reclaimed || !is_node(map, f) || !folio_test_locked(f) ||
	    !folio_test_uptodate(f) || folio_test_dirty(f) || folio_test_writeback(f))
		return;
	generation = atomic64_read(&epoch);
	s = acquire(map, f->index);
	if (!s) {
		atomic64_inc(&skipped);
		return;
	}
	data = kmap_local_folio(f, 0);
	if (matches(s, map, f->index)) {
		p = zs_map_object(pool, s->handle, ZS_MM_RO);
		len = LZ4_decompress_safe(p, previous, s->len, PAGE_SIZE);
		zs_unmap_object(pool, s->handle);
		if (len != PAGE_SIZE)
			atomic64_inc(&errors);
		else if (!memcmp(data, previous, PAGE_SIZE))
			atomic64_inc(&identical);
		else
			atomic64_inc(&changed);
		memzero_explicit(previous, PAGE_SIZE);
	}
	len = LZ4_compress_default(data, compressed, PAGE_SIZE, PAGE_SIZE / 2, scratch);
	kunmap_local(data);
	discard(s);
	if (len <= 0)
		goto out;
	handle = zs_malloc(pool, len, GFP_NOWAIT | __GFP_NOWARN);
	if (!handle || IS_ERR_VALUE(handle))
		goto out;
	p = zs_map_object(pool, handle, ZS_MM_WO);
	memcpy(p, compressed, len);
	zs_unmap_object(pool, handle);
	*s = (struct sample){ map->host->i_sb->s_dev, f->index, handle, len, generation };
	atomic64_inc(&saved);
out:
	memzero_explicit(compressed, PAGE_SIZE / 2);
	atomic_set_release(&busy, 0);
}

static void failed(void *ctx, struct address_space *map, struct folio *f,
		   bool reclaimed)
{
	struct sample *s;

	if (!reclaimed || !is_node(map, f))
		return;
	s = acquire(map, f->index);
	if (!s) {
		/* Invalidate in-flight snapshots too. Never block reclaim. */
		atomic64_inc(&epoch);
		atomic64_inc(&skipped_failures);
		return;
	}
	if (matches(s, map, f->index)) {
		discard(s);
		atomic64_inc(&invalidated);
	}
	atomic_set_release(&busy, 0);
}

static void lookup(void *ctx, struct address_space *map, struct folio *f)
{
	struct sample *s;
	pgoff_t index;

	if (!is_node(map, f))
		return;
	index = READ_ONCE(f->index);
	s = acquire(map, index);
	if (!s)
		return;
	if (matches(s, map, index))
		atomic64_inc(&lookups);
	atomic_set_release(&busy, 0);
}

static int show(struct seq_file *m, void *unused)
{
	seq_printf(m, "busy_skips %lld\nfailed_skips %lld\n",
		   atomic64_read(&skipped), atomic64_read(&skipped_failures));
	seq_printf(m, "snapshots %lld\ntag_matches %lld\ninvalidated %lld\n",
		   atomic64_read(&saved), atomic64_read(&lookups), atomic64_read(&invalidated));
	seq_printf(m, "identical %lld\nchanged %lld\ndecode_errors %lld\npages %lu\n",
		   atomic64_read(&identical), atomic64_read(&changed),
		   atomic64_read(&errors), zs_get_total_pages(pool));
	return 0;
}

static void release_cache(void)
{
	int i;

	tracepoint_synchronize_unregister();
	for (i = 0; i < ARRAY_SIZE(cache); i++)
		discard(&cache[i]);
	zs_destroy_pool(pool);
	kfree_sensitive(scratch);
	kfree_sensitive(previous);
	kfree_sensitive(compressed);
}

static int __init node_cache_init(void)
{
	int rc = -ENOMEM;

	if (!shadow)
		return -EOPNOTSUPP;
	pool = zs_create_pool("annibale_node_shadow");
	if (!pool)
		return -ENOMEM;
	scratch = kmalloc(LZ4_MEM_COMPRESS, GFP_KERNEL);
	compressed = kmalloc(PAGE_SIZE / 2, GFP_KERNEL);
	previous = kmalloc(PAGE_SIZE, GFP_KERNEL);
	if (!scratch || !compressed || !previous)
		goto free;
	rc = register_trace_android_vh_filemap_get_folio_end(lookup, NULL);
	if (rc)
		goto free;
	rc = register_trace_android_vh_remove_mapping_failed(failed, NULL);
	if (rc)
		goto lookup;
	rc = register_trace_android_vh_remove_mapping(remember, NULL);
	if (rc)
		goto failed;
	entry = proc_create_single("node_cache_shadow", 0400, NULL, show);
	if (entry)
		return 0;
	rc = -ENOMEM;
	unregister_trace_android_vh_remove_mapping(remember, NULL);
failed:
	unregister_trace_android_vh_remove_mapping_failed(failed, NULL);
lookup:
	unregister_trace_android_vh_filemap_get_folio_end(lookup, NULL);
free:
	release_cache();
	return rc;
}

static void __exit node_cache_exit(void)
{
	proc_remove(entry);
	unregister_trace_android_vh_remove_mapping(remember, NULL);
	unregister_trace_android_vh_remove_mapping_failed(failed, NULL);
	unregister_trace_android_vh_filemap_get_folio_end(lookup, NULL);
	release_cache();
}

module_init(node_cache_init);
module_exit(node_cache_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Bounded F2FS node compression and reuse measurements");
