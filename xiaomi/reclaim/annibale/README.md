# Annibale scene reclaim policy

The 4 KiB build uses the shared AOSP and HyperOS controls. The kswapd and
direct reclaim defaults are 160 and 60. The initial free swap threshold is
25,600 pages. Below that threshold the callback selects zero. The proc
control accepts a single assignment per write to s_anon_swappiness,
h_anon_swappiness or free_swap_threshold. Values range from 0 through 200.
The threshold input uses 10 MiB units and its readback is in pages.
The proc entry is root-writable by default. Check the ROM service identity
and SELinux policy before enabling a userspace writer.

The optional os4_foreground module parameter defaults to false for the
shared build. Setting it to true enables the OS4 preference for file
reclaim above 51,200 inactive file pages for a foreground task or the
MIUI launcher. The swapon01 thread and kswapd do not take that branch.

The shared stage uses the common policy. An explicit --os4-services
stage writes the OS4 parameter into vendor_dlkm/lib/modules/modules.options
for Android libmodprobe. A custom ROM loader must read that file to
select the additional rule.

The implementation uses the public Android vendor hook in vmscan.h.
[Xiaomi byron-w-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/3d7aea9f6afa76666a57c879de9d646059edb71f/drivers/xiaomi/scene_swappiness/scene_swappiness.c)
corroborates the units and defaults.
[Community notes on the two policy versions](https://github.com/klarnet2009/dada-closed-modules/tree/3c6328d3485aa7a630fe39af99f5a7d3e6e4f58e/reconstructed/scene_swappiness)
were checked against the two Annibale references. Verify swap pressure
and UI latency on the target before including this in release images.
