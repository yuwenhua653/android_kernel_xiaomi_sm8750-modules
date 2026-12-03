// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/ioctl.h>
#include <sys/types.h>
#include <unistd.h>

#define __user
#define __init
#define __exit
#define THIS_MODULE NULL
#define EXPORT_SYMBOL(x)
#define module_init(x)
#define module_exit(x)
#define MODULE_LICENSE(x)
#define MODULE_DESCRIPTION(x)
#define pr_debug(...) ((void)0)
#define GFP_KERNEL 0
#define min_t(t,a,b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define MKDEV(n,m) ((n)*256+(m))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define PTR_ERR(p) ((intptr_t)(p))
#define DEFINE_MUTEX(n) pthread_mutex_t n = PTHREAD_MUTEX_INITIALIZER
#define DECLARE_WAIT_QUEUE_HEAD(n) int n
#define mutex_lock pthread_mutex_lock
#define mutex_unlock pthread_mutex_unlock

typedef unsigned int __poll_t;
typedef int poll_table;
struct inode { int n; };
struct file { int n; };
struct device { int n; };
struct class { int n; };
struct file_operations {
	void *owner;
	ssize_t (*read)(struct file *, char *, size_t, loff_t *);
	ssize_t (*write)(struct file *, const char *, size_t, loff_t *);
	__poll_t (*poll)(struct file *, poll_table *);
	long (*unlocked_ioctl)(struct file *, unsigned int, unsigned long);
	int (*release)(struct inode *, struct file *);
};
struct kfifo { char bytes[8192]; unsigned int used; };
static unsigned int kfifo_len(const struct kfifo *f) { return f->used; }
static unsigned int kfifo_avail(const struct kfifo *f) { return sizeof(f->bytes) - f->used; }
static int kfifo_is_empty(const struct kfifo *f) { return !f->used; }
static unsigned int kfifo_in(struct kfifo *f, const void *p, unsigned int n)
{ assert(n <= kfifo_avail(f)); memcpy(f->bytes + f->used, p, n); f->used += n; return n; }
static unsigned int kfifo_out_peek(struct kfifo *f, void *p, unsigned int n)
{ if (n > f->used) n = f->used; memcpy(p, f->bytes, n); return n; }
static unsigned int kfifo_out(struct kfifo *f, void *p, unsigned int n)
{
	n = kfifo_out_peek(f, p, n);
	memmove(f->bytes, f->bytes+n, f->used-n);
	f->used -= n; return n;
}
static pthread_mutex_t wait_lock = PTHREAD_MUTEX_INITIALIZER;
static void wake_up_interruptible(int *w)
{ pthread_mutex_lock(&wait_lock); (*w)++; pthread_mutex_unlock(&wait_lock); }
static void poll_wait(struct file *f, int *w, poll_table *q) { }
static int copy_to_user(void *to, const void *from, size_t n)
{ if (!to) return (int)n; memcpy(to, from, n); return 0; }
static int copy_from_user(void *to, const void *from, size_t n)
{ if (!from) return (int)n; memcpy(to, from, n); return 0; }
#define current_uid() getuid()
#define from_kuid(a,b) (b)
#define task_pid_nr(p) getpid()
static int fail_at, live;
static int kfifo_alloc(struct kfifo *f, size_t n, int g)
{ assert(n == 6192 && !live); if (fail_at == 1) return -ENOMEM; f->used = 0; live++; return 0; }
static void kfifo_free(struct kfifo *f) { assert(live == 1); live--; }
static int register_chrdev(int m, const char *n, const struct file_operations *ops)
{ assert(live == 1 && !strcmp(n,"camlog")); if (fail_at == 2) return -EBUSY; live++; return 240; }
static void unregister_chrdev(int major, const char *n) { assert(live == 2 && major == 240); live--; }
static struct class *class_create(const char *name)
{ assert(live == 2); if (fail_at == 3) return (void *)(intptr_t)-ENOSPC; live++; return (void *)3; }
static void class_destroy(struct class *c) { assert(live == 3); live--; }
static struct device *device_create(struct class *c, void *p, int devt, void *v, const char *name)
{ assert(live == 3); if (fail_at == 4) return (void *)(intptr_t)-ENXIO; live++; return (void *)4; }
static void device_destroy(struct class *c, int devt) { assert(live == 4); live--; }

#include "driver.inc"

static int queue_bytes(void)
{
	int bytes = -1;
	assert(!cameralog_ioctl(NULL, 0x80044d04, (unsigned long)&bytes));
	return bytes;
}
static void *writer(void *arg)
{
	char message[64];
	size_t len = (size_t)snprintf(message, sizeof(message), "writer-%ld", (long)arg);
	for (int i = 0; i < 100; i++)
		assert(cameralog_write(NULL, message, len, NULL) == (ssize_t)len);
	return NULL;
}
int main(void)
{
	const int errors[] = {0, -ENOMEM, -EBUSY, -ENOSPC, -ENXIO};
	char buf[MESSAGE_MAX+1], data[MESSAGE_MAX+8];
	pthread_t threads[3];
	for (fail_at = 1; fail_at <= 4; fail_at++) {
		assert(cameralog_init() == errors[fail_at]);
		assert(live == 0);
	}
	fail_at = 0;
	assert(!cameralog_init());
	assert(cameralog_poll(NULL, NULL) == 0);
	assert(cameralog_read(NULL, buf, sizeof(buf), NULL) == 0);
	assert(cameralog_write(NULL, NULL, 4, NULL) == -EFAULT && !queue_bytes());
	assert(cameralog_write(NULL,"long message",12,NULL) == 12);
	assert(cameralog_write(NULL,"x",1,NULL) == 1);
	memset(buf, 0x5a, sizeof(buf));
	assert(!cameralog_ioctl(NULL, 0x80084d05, (unsigned long)buf));
	assert(!strcmp(buf,"x") && buf[2]==0x5a);
	assert(cameralog_read(NULL, buf, 1, NULL) == -EMSGSIZE);
	assert(cameralog_read(NULL, NULL, 12, NULL) == -EFAULT);
	assert(queue_bytes()==2*1032 && cameralog_poll(NULL,NULL) == (EPOLLIN | EPOLLRDNORM));
	assert(cameralog_read(NULL,buf,12,NULL) == 12 && !memcmp(buf,"long message",12));
	assert(cameralog_read(NULL,buf,1,NULL) == 1 && buf[0]=='x');
	memset(data, 'z', sizeof(data));
	assert(cameralog_write(NULL, data, sizeof(data), NULL) == 1023);
	assert(cameralog_read(NULL, buf, sizeof(buf), NULL) == 1023);
	for (char i='a'; i<='h'; i++) assert(cameralog_write(NULL,&i,1,NULL)==1);
	assert(queue_bytes()==7*1032);
	assert(cameralog_read(NULL,buf,1,NULL)==1 && buf[0]=='b');
	assert(!cameralog_ioctl(NULL,0x40044d02,0) && !queue_bytes());
	int level=7;
	assert(!cameralog_ioctl(NULL,0x40044d03,(unsigned long)&level) && debug_level==7);
	assert(!cameralog_ioctl(NULL,0x40044d01,0) && !debug_level);
	assert(!cameralog_ioctl(NULL,0x40044d06,0) && debug_level==1);
	assert(!cameralog_ioctl(NULL,0x40044d07,0) && !debug_level);
	assert(cameralog_ioctl(NULL,0x80084d05,0)==-EFAULT);
	assert(cameralog_ioctl(NULL,0x40044d03,0)==-EFAULT);
	assert(cameralog_ioctl(NULL,0x80044d04,0)==-EFAULT);
	assert(cameralog_ioctl(NULL,0x40044d04,0)==-ENOTTY);
	for (long i=0; i<3; i++) assert(!pthread_create(&threads[i],NULL,writer,(void *)i));
	for (int i=0; i<3; i++) assert(!pthread_join(threads[i],NULL));
	assert(queue_bytes()==7*1032);
	while (queue_bytes()) {
		assert(cameralog_read(NULL,buf,sizeof(buf),NULL)==8);
		assert(!memcmp(buf,"writer-",7));
	}
	cameralog_exit();
	assert(!live);
	return 0;
}
