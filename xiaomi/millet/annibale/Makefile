# SPDX-License-Identifier: GPL-2.0-only
obj-m += millet_core.o millet_hs.o millet_pkg.o millet_sig.o
millet_core-y := core.o uid.o
ifeq ($(CONFIG_CGROUP_FREEZER),y)
obj-m += millet_oem_cgroup.o
endif
CFLAGS_binder_gki.o += -I$(srctree)/drivers/android
obj-m += binder_gki.o millet_binder.o
CFLAGS_dump_binder.o += -I$(srctree)/drivers/android
obj-m += dump_binder.o
