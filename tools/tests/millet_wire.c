// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
#include "uapi/millet.h"
struct timespec64 { long tv_sec, tv_nsec; };
static void ktime_get_ts64(struct timespec64 *ts)
{
	ts->tv_sec = 37;
	ts->tv_nsec = 42;
}
#include "event.inc"
static void common(const struct millet_data *d)
{
	assert(d->src_port == MILLET_KERNEL_ID);
	assert(d->dst_port == MILLET_USER_ID);
	assert(d->tm.sec == 37 && d->tm.nsec == 42);
	for(int i = 1; i < EXT_LEN; i++) assert(!d->pri[i]);
}
int main(void)
{
	assert(sizeof(struct millet_data) == 144 && sizeof(struct millet_userconf) == 80);
	assert(offsetof(struct millet_data,mod) == 104 && offsetof(struct millet_userconf,mod) == 72);
	assert(NETLINK_MILLET == 31);
	assert(ADD_CORE_UID == 100 && DEL_CORE_BLACK_UID == 105);
	assert(BINDER_TRANS_NO_FREEZEBINDER == 4);
	struct millet_data a,o;
	memset(&a, 0xa5, sizeof(a));
	for(int owner = 1; owner < MILLET_TYPES_NUM; ++owner) {
		a.owner = owner;
		a.msg_type = LOOPBACK_MSG;
		memset(&o, 0xcc, sizeof(o));
		fill_event(&o,&a,owner);
		common(&o);
		assert(!o.pri[0] && !o.uid && o.owner == owner && o.monitor == owner);
		for(size_t i=0;i<sizeof(o.mod);i++) assert(!((unsigned char*)&o.mod)[i]);
	}
	a.msg_type = MSG_TO_USER;
	a.uid = 12345;
	a.owner = BINDER_TYPE;
	a.mod.k_priv.binder.trans.tf_oneway=true;
	fill_event(&o,&a,BINDER_TYPE);
	common(&o);
	assert(!o.mod.k_priv.binder.trans.src_task && !o.mod.k_priv.binder.trans.dst_task);
	assert(o.uid == 12345 && o.mod.k_priv.binder.trans.tf_oneway);
	for(size_t i=0;i<sizeof(o);i++)
		if((i>=12 && i<16) || (i>=36 && i<40) || (i>=137 && i<140))
			assert(!((unsigned char*)&o)[i]);
	a.owner = SIG_TYPE;
	fill_event(&o,&a,SIG_TYPE);
	common(&o);
	assert(!o.mod.k_priv.sig.caller_task && !o.mod.k_priv.sig.killed_task);
	a.owner = BINDER_ST_TYPE;
	fill_event(&o,&a,BINDER_TYPE);
	common(&o);
	assert(o.monitor == BINDER_TYPE && !o.mod.k_priv.binder.stat.task);
	a.owner = PKG_TYPE;
	a.mod.k_priv.pkg.pkg_owner = 12345;
	fill_event(&o,&a,PKG_TYPE);
	common(&o);
	assert(o.mod.k_priv.pkg.pkg_owner == 12345 && !o.pri[0]);
	for(size_t i=8;i<sizeof(o.mod);i++) assert(!((unsigned char*)&o.mod)[i]);
	puts("PASS Millet LP64 layout, constants, loopback, package/binder/signal privacy and padding");
}
