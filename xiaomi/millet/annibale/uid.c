// SPDX-License-Identifier: GPL-2.0-only
/* Annibale Millet UID sets. Keep the OS3 slots live alongside the OS4 API. */
#include <linux/hashtable.h>
#include <linux/module.h>
#include <linux/slab.h>
#include "millet.h"

atomic_t core_uid_rec[CORE_UID_SLOTS];
EXPORT_SYMBOL_GPL(core_uid_rec);
atomic_t core_black_pid_rec[BLACK_SLOTS];
EXPORT_SYMBOL_GPL(core_black_pid_rec);
atomic_t core_black_uid_rec[BLACK_SLOTS];
EXPORT_SYMBOL_GPL(core_black_uid_rec);
int freezebinder_enable;
EXPORT_SYMBOL_GPL(freezebinder_enable);

#define HASH_LIMIT	1024

struct uid_entry {
	struct hlist_node node;
	uid_t uid;
};

struct uid_set {
	spinlock_t lock;
	DECLARE_HASHTABLE(table, 6);
	unsigned int count;
	atomic_t *slots;
};

static struct uid_set core = {
	.lock = __SPIN_LOCK_UNLOCKED(core.lock),
	.slots = core_uid_rec,
};
static struct uid_set packets = {
	.lock = __SPIN_LOCK_UNLOCKED(packets.lock),
};

/* The first 74 core UIDs also back core_uid_rec for the older ABI. */
static int uid_insert(struct uid_set *set, uid_t uid)
{
	struct uid_entry *entry, *new;
	int i, slot = -1, ret = 0;

	if (!uid || uid > INT_MAX)
		return -EINVAL;
	new = kmalloc(sizeof(*new), GFP_KERNEL);
	spin_lock_bh(&set->lock);
	if (set->slots) {
		for (i = 0; i < CORE_UID_SLOTS; i++) {
			int val = atomic_read(&set->slots[i]);

			if (val == uid)
				goto out;
			if (!val && slot < 0)
				slot = i;
		}
	}
	hash_for_each_possible(set->table, entry, node, uid)
		if (entry->uid == uid)
			goto out;
	if (slot >= 0)
		atomic_set(&set->slots[slot], uid);
	else if (set->count >= HASH_LIMIT)
		ret = -ENOSPC;
	else if (!new)
		ret = -ENOMEM;
	else {
		new->uid = uid;
		hash_add(set->table, &new->node, uid);
		set->count++;
		new = NULL;
	}
out:
	spin_unlock_bh(&set->lock);
	kfree(new);
	return ret;
}

/* Atomic consumption matters when packets arrive on different CPUs. */
static int uid_match(struct uid_set *set, uid_t uid, bool consume)
{
	struct uid_entry *entry;
	int i, found = 0;

	if (!uid)
		return 0;
	spin_lock_bh(&set->lock);
	if (set->slots) {
		for (i = 0; i < CORE_UID_SLOTS; i++) {
			if (atomic_read(&set->slots[i]) != uid)
				continue;
			if (consume)
				atomic_set(&set->slots[i], 0);
			found = 1;
			goto out;
		}
	}
	hash_for_each_possible(set->table, entry, node, uid) {
		if (entry->uid != uid)
			continue;
		if (consume) {
			hash_del(&entry->node);
			set->count--;
			kfree(entry);
		}
		found = 1;
		break;
	}
out:
	spin_unlock_bh(&set->lock);
	return found;
}

static void uid_flush(struct uid_set *set)
{
	struct uid_entry *entry;
	struct hlist_node *tmp;
	HLIST_HEAD(discard);
	int i;

	spin_lock_bh(&set->lock);
	if (set->slots)
		for (i = 0; i < CORE_UID_SLOTS; i++)
			atomic_set(&set->slots[i], 0);
	hash_for_each_safe(set->table, i, tmp, entry, node) {
		hash_del(&entry->node);
		hlist_add_head(&entry->node, &discard);
	}
	set->count = 0;
	spin_unlock_bh(&set->lock);
	hlist_for_each_entry_safe(entry, tmp, &discard, node)
		kfree(entry);
}

static void uid_dump(struct uid_set *set, struct seq_file *m, const char *sep)
{
	struct uid_entry *entry;
	uid_t *snapshot;
	int n = 0, i;

	snapshot = kmalloc_array(HASH_LIMIT + CORE_UID_SLOTS, sizeof(uid_t), GFP_KERNEL);
	if (!snapshot)
		return;
	spin_lock_bh(&set->lock);
	if (set->slots) {
		for (i = 0; i < CORE_UID_SLOTS; i++) {
			int val = atomic_read(&set->slots[i]);

			if (val)
				snapshot[n++] = val;
		}
	}
	hash_for_each(set->table, i, entry, node)
		snapshot[n++] = entry->uid;
	spin_unlock_bh(&set->lock);
	for (i = 0; i < n; i++)
		seq_printf(m, "%u%s", snapshot[i], sep);
	kfree(snapshot);
}

int core_uid_hash_add(uid_t uid)
{
	return uid_insert(&core, uid);
}
EXPORT_SYMBOL_GPL(core_uid_hash_add);

int core_uid_hash_del(uid_t uid)
{
	return uid_match(&core, uid, true) ? 0 : -ENOENT;
}
EXPORT_SYMBOL_GPL(core_uid_hash_del);

int core_uid_hash_find(uid_t uid)
{
	return uid_match(&core, uid, false);
}
EXPORT_SYMBOL_GPL(core_uid_hash_find);

void core_uid_hash_clear(void)
{
	uid_flush(&core);
}
EXPORT_SYMBOL_GPL(core_uid_hash_clear);

void core_uid_hash_show(struct seq_file *m, char *sep)
{
	uid_dump(&core, m, sep);
}
EXPORT_SYMBOL_GPL(core_uid_hash_show);

int uid_rec_hash_add(uid_t uid)
{
	return uid_insert(&packets, uid);
}
EXPORT_SYMBOL_GPL(uid_rec_hash_add);

int uid_rec_hash_del(uid_t uid)
{
	return uid_match(&packets, uid, true) ? 0 : -ENOENT;
}
EXPORT_SYMBOL_GPL(uid_rec_hash_del);

int uid_rec_hash_find(uid_t uid)
{
	return uid_match(&packets, uid, false);
}
EXPORT_SYMBOL_GPL(uid_rec_hash_find);

int uid_rec_hash_find_and_clear(uid_t uid)
{
	return uid_match(&packets, uid, true);
}
EXPORT_SYMBOL_GPL(uid_rec_hash_find_and_clear);

void uid_rec_hash_clear(void)
{
	uid_flush(&packets);
}
EXPORT_SYMBOL_GPL(uid_rec_hash_clear);

void uid_rec_hash_show(struct seq_file *m, char *sep)
{
	uid_dump(&packets, m, sep);
}
EXPORT_SYMBOL_GPL(uid_rec_hash_show);
