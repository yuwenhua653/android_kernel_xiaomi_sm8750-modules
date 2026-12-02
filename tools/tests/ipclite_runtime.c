// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <threads.h>

typedef int (*IPCLite_Client)(uint32_t, int64_t, void *);
struct ipclite_client { IPCLite_Client callback; void *priv_data; };
struct ipclite_channel { int remote_pid; };
static struct ipclite_client test_client_slot, *test_client;
static mtx_t test_client_lock, state;
static cnd_t changed;
static int readers, in_callback, in_grace, release_callback, calls, cookie;
static int fail_partition, fail_directory, fail_file, refs, files;
static int global_memory, kernel_kobj, kobj, *sysfs_dir;
static struct { int attr; } ipclite_test_params;

#define IPCLITE_OS_LOG(...) ((void)0)
#define pr_info(...) ((void)0)
#define pr_err(...) ((void)0)
#define __init
#define __exit
#define ALIGN(n, a) (n)
#define mutex_lock mtx_lock
#define mutex_unlock mtx_unlock
#define ipclite_register_test_client ipclite_register_test_client_v0
#define rcu_access_pointer(p) (p)
#define rcu_dereference(p) read_client()
#define rcu_assign_pointer(p, v) write_client(v)
#define RCU_INIT_POINTER(p, v) write_client(v)

static struct ipclite_client *read_client(void)
{
	struct ipclite_client *client;
	mtx_lock(&state);
	client = test_client;
	mtx_unlock(&state);
	return client;
}
static void write_client(struct ipclite_client *client)
{
	mtx_lock(&state);
	test_client = client;
	mtx_unlock(&state);
}
static void rcu_read_lock(void)
{
	mtx_lock(&state);
	++readers;
	mtx_unlock(&state);
}
static void rcu_read_unlock(void)
{
	mtx_lock(&state);
	--readers;
	cnd_broadcast(&changed);
	mtx_unlock(&state);
}
static void synchronize_rcu(void)
{
	mtx_lock(&state);
	assert(!test_client);
	in_grace = 1;
	cnd_broadcast(&changed);
	while (readers)
		cnd_wait(&changed, &state);
	mtx_unlock(&state);
}
static void ipclite_rx_peak(struct ipclite_channel *c, uint64_t *data, size_t n)
{
	assert(c->remote_pid == 3 && n == 8);
	*data = 42;
}
static void ipclite_rx_advance(struct ipclite_channel *c, size_t n)
{
	assert(c->remote_pid == 3 && n == 8);
}
static int ipclite_test_callback_fn(uint32_t id, int64_t data, void *priv)
{
	assert(id == 3 && data == 42 && priv == &cookie);
	mtx_lock(&state);
	assert(readers);
	++calls;
	in_callback = 1;
	cnd_broadcast(&changed);
	while (!release_callback)
		cnd_wait(&changed, &state);
	mtx_unlock(&state);
	return 0;
}
static int get_global_partition_info(int *p)
{
	assert(p == &global_memory);
	return fail_partition;
}
static int *kobject_create_and_add(const char *name, int parent)
{
	(void)name;
	(void)parent;
	if (fail_directory)
		return NULL;
	++refs;
	return &kobj;
}
static void kobject_put(int *p)
{
	assert(p == &kobj && refs == 1 && !files);
	--refs;
}
static int sysfs_create_file(int *p, int *attr)
{
	assert(p == &kobj && attr == &ipclite_test_params.attr && refs == 1);
	if (fail_file)
		return fail_file;
	++files;
	return 0;
}
static void sysfs_remove_file(int *p, int *attr)
{
	assert(p == &kobj && attr == &ipclite_test_params.attr && files == 1);
	/* Active sysfs requests must drain while the registered IRQ still works. */
	assert(read_client() != NULL);
	--files;
}

#include "ipclite_under_test.inc"

static int receive(void *unused)
{
	struct ipclite_channel channel = {3};
	(void)unused;
	return ipclite_rx_test_data(&channel, 8);
}
static int detach(void *unused)
{
	(void)unused;
	ipclite_unregister_test_client(ipclite_test_callback_fn, &cookie);
	return 0;
}
int main(void)
{
	thrd_t irq, removal;
	int res;
	assert(mtx_init(&state, mtx_plain) == thrd_success);
	assert(mtx_init(&test_client_lock, mtx_plain) == thrd_success);
	assert(cnd_init(&changed) == thrd_success);
	assert(ipclite_register_test_client(NULL, NULL) == -EINVAL);
	assert(ipclite_register_test_client(ipclite_test_callback_fn, &cookie) == 0);
	assert(ipclite_test_init() == -EBUSY);
	ipclite_unregister_test_client(ipclite_test_callback_fn, NULL);
	assert(read_client()->priv_data == &cookie);
	assert(thrd_create(&irq, receive, NULL) == thrd_success);
	mtx_lock(&state);
	while (!in_callback)
		cnd_wait(&changed, &state);
	mtx_unlock(&state);
	assert(thrd_create(&removal, detach, NULL) == thrd_success);
	mtx_lock(&state);
	while (!in_grace)
		cnd_wait(&changed, &state);
	assert(test_client_slot.priv_data == &cookie);
	mtx_unlock(&state);
	assert(receive(NULL) == 0);
	mtx_lock(&state);
	assert(calls == 1);
	release_callback = 1;
	cnd_broadcast(&changed);
	mtx_unlock(&state);
	assert(thrd_join(irq, &res) == thrd_success && !res);
	assert(thrd_join(removal, &res) == thrd_success && !res);
	assert(!read_client() && !test_client_slot.callback);

	fail_partition = -EIO;
	assert(ipclite_test_init() == -EIO && !read_client());
	fail_partition = 0;
	fail_directory = 1;
	assert(ipclite_test_init() == -ENOMEM && !read_client() && !refs);
	fail_directory = 0;
	fail_file = -EACCES;
	assert(ipclite_test_init() == -EACCES && !read_client() && !refs && !sysfs_dir);
	fail_file = 0;
	assert(ipclite_test_init() == 0 && files == 1);
	ipclite_test_exit();
	assert(!files && !refs && !read_client() && !sysfs_dir);
	return 0;
}
