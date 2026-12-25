// SPDX-License-Identifier: GPL-2.0-only
/* Codec and hook fakes isolate ownership, failure and concurrency decisions. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define atomic64_t long long
#define atomic_t int
#define ATOMIC_INIT(v) (v)
#define atomic64_inc(v) (++*(v))
#define atomic64_read(v) (*(v))
#define atomic_cmpxchg_acquire(p,a,b) __sync_val_compare_and_swap(p,a,b)
#define atomic_set_release(p,v) (*(p)=(v))
#define __init
#define __exit
#define ENOMEM 12
#define EOPNOTSUPP 95
#define module_init(x)
#define module_exit(x)
#define module_param(x,t,m)
#define MODULE_DESCRIPTION(x)
#define MODULE_LICENSE(x)
#define PAGE_SIZE 4096
#define F2FS_SUPER_MAGIC 0xf2f52010
#define LZ4_MEM_COMPRESS 16384
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define READ_ONCE(x) (x)
#define folio_test_large(f) false
#define folio_test_anon(f) false
#define folio_test_swapcache(f) false
#define folio_test_writeback(f) false
#define folio_test_dirty(f) ((f)->dirty)
#define folio_test_uptodate(f) true
#define folio_test_locked(f) true
#define kmap_local_folio(f,n) ((f)->buf)
#define kunmap_local(p)
#define kfree_sensitive(p) free(p)
#define kmalloc(n,flags) malloc(n)
#define memzero_explicit(p,n) memset(p,0,n)
#define IS_ERR_VALUE(x) ((x)==~0UL)
#define zs_map_object(pool,h,mode) ((void *)(h))
#define zs_unmap_object(pool,h)
#define zs_create_pool(n) malloc(1)
#define zs_destroy_pool(p) free(p)
#define zs_malloc(p,n,g) (fail_alloc ? ~0UL : (unsigned long)malloc(n))
#define zs_free(p,h) do { assert(!*(unsigned char *)(h)); free((void *)(h)); } while (0)
#define seq_printf(m,fmt,...) ((void)0)
#define tracepoint_synchronize_unregister() ((void)0)
#define proc_create_single(name,mode,parent,fn) ((void)&fn, fail == 4 ? NULL : malloc(1))
#define proc_remove(p) free(p)
#define hook(f,n) ((void)&f, fail == n ? -n : (active++,0))
#define register_trace_android_vh_filemap_get_folio_end(f,x) hook(f,1)
#define register_trace_android_vh_remove_mapping_failed(f,x) hook(f,2)
#define register_trace_android_vh_remove_mapping(f,x) hook(f,3)
#define unregister_trace_android_vh_remove_mapping(f,x) active--
#define unregister_trace_android_vh_remove_mapping_failed(f,x) active--
#define unregister_trace_android_vh_filemap_get_folio_end(f,x) active--
typedef unsigned long pgoff_t;
struct super_block { unsigned int s_magic; dev_t s_dev; };
struct inode { struct super_block *i_sb; int i_ino; };
struct address_space { struct inode *host; };
struct folio { pgoff_t index; bool dirty; unsigned char buf[PAGE_SIZE]; };
struct seq_file;
static int active, fail, fail_alloc, corrupt;

static int LZ4_compress_default(void *src, char *out, int size, int cap, void *work)
{
	assert(size == PAGE_SIZE && cap == PAGE_SIZE / 2);
	*out = *(unsigned char *)src;
	return 1;
}
static int LZ4_decompress_safe(void *p, char *out, int len, int size)
{
	assert(len == 1);
	memset(out, *(unsigned char *)p, size);
	return corrupt ? -1 : size;
}
#include "node_cache.c"

int main(void)
{
	struct super_block sb = { F2FS_SUPER_MAGIC, 1 };
	struct inode inode = { &sb, 1 };
	struct address_space m = { &inode };
	struct folio f = { .index = 5 };
	int i;

	assert(node_cache_init() == -EOPNOTSUPP);
	shadow = true;
	for (fail = 1; fail <= 4; fail++)
		assert(node_cache_init() < 0 && !active);
	fail = 0;
	assert(!node_cache_init() && active == 3);
	memset(f.buf, 23, PAGE_SIZE);
	f.dirty = true;
	remember(NULL, &m, &f, true);
	f.dirty = false;
	busy = 1;
	remember(NULL, &m, &f, true);
	busy = 0;
	remember(NULL, &m, &f, false);
	assert(!saved);
	remember(NULL, &m, &f, true);
	lookup(NULL, &m, &f);
	remember(NULL, &m, &f, true);
	assert(lookups == 1 && identical == 1);
	memset(f.buf, 25, PAGE_SIZE);
	remember(NULL, &m, &f, true);
	assert(changed == 1);
	corrupt = 1;
	remember(NULL, &m, &f, true);
	assert(errors == 1);
	failed(NULL, &m, &f, true);
	lookup(NULL, &m, &f);
	assert(invalidated == 1 && lookups == 1);
	fail_alloc = 1;
	remember(NULL, &m, &f, true);
	assert(saved == 4 && skipped == 1);
	fail_alloc = 0;
	remember(NULL, &m, &f, true);
	busy = 1;
	failed(NULL, &m, &f, true);
	busy = 0;
	lookup(NULL, &m, &f);
	assert(lookups == 1 && skipped_failures == 1 && epoch == 1);
	fail_alloc = 0;
	for (i = 0; i < 512; i++) {
		f.index = i;
		remember(NULL, &m, &f, true);
	}
	for (i = 0; i < PAGE_SIZE; i++)
		assert(f.buf[i] == 25);
	node_cache_exit();
	assert(!active);
	return 0;
}
