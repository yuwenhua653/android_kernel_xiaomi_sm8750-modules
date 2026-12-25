// SPDX-License-Identifier: GPL-2.0-only
/* Annibale, passive MIST adapter. Interfaces derived from MiCode songyuan-w-oss.
 * No clock writes, no DCVS votes and no retention of borrowed timers.
 */
#include <linux/cpumask.h>
#include <linux/hrtimer.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <soc/qcom/dcvs.h>
#include <soc/qcom/pmu_lib.h>
#include <soc/qcom/qcom_stats.h>
#include "mist_math.h"

typedef void (*mi_dflt_bw_update_cb)(void);
typedef void (*mi_dflt_lat_update_cb)(int cpu, ktime_t new_time, struct qcom_pmu_data *stats);
typedef void (*mi_dflt_lat_cal_cb)(void);

static struct proc_dir_entry *entry;
static DEFINE_MUTEX(sample_lock);
static DEFINE_SPINLOCK(frame_lock);
static mi_dflt_bw_update_cb bw_cb;
static mi_dflt_lat_update_cb lat_cb;
static mi_dflt_lat_cal_cb cal_cb;
static struct ddr_freq_residency prev[20];
static int prev_count;
static u32 mhz;
static unsigned long valid_until;
static int dflt_latency_requested, dflt_latency_enable, dflt_bwmon_enable;
static unsigned int gflt_enable, gflt_wait_threshold = 10;
module_param_named(dflt_latency_enable, dflt_latency_requested, int, 0400);
module_param(dflt_bwmon_enable, int, 0400);
module_param(gflt_enable, uint, 0400);
module_param(gflt_wait_threshold, uint, 0400);
static bool sampling[2], vote_start;
static u32 bandwidth[2], observed_ib[2], peak_mhz[2];
static struct gflt_load_info gpu[2];
struct counters {
	u64 cycles, stalled, instructions[2], misses[2];
	u32 rate[2];
};
static DEFINE_PER_CPU(struct counters, counts);

int mi_dflt_get_latency_enable(void)
{
	return READ_ONCE(dflt_latency_enable);
}
EXPORT_SYMBOL_GPL(mi_dflt_get_latency_enable);

int mi_dflt_get_latency_enable_from_user(void)
{
	return dflt_latency_requested;
}
EXPORT_SYMBOL_GPL(mi_dflt_get_latency_enable_from_user);

void mi_dflt_set_latency_enable(int on)
{
	WRITE_ONCE(dflt_latency_enable, !!on);
}
EXPORT_SYMBOL_GPL(mi_dflt_set_latency_enable);

bool mi_dflt_get_latency_vote_start(void)
{
	return READ_ONCE(vote_start);
}
EXPORT_SYMBOL_GPL(mi_dflt_get_latency_vote_start);

void mi_dflt_set_latency_vote_start(bool start)
{
	WRITE_ONCE(vote_start, start);
}
EXPORT_SYMBOL_GPL(mi_dflt_set_latency_vote_start);

/* Report the actual policy of this observer: no memory frequency requests. */
int mist_ddr_vote_enable(void)
{
	return 0;
}
EXPORT_SYMBOL_GPL(mist_ddr_vote_enable);

int mi_dflt_get_bwmon_enable(void)
{
	return READ_ONCE(dflt_bwmon_enable);
}
EXPORT_SYMBOL_GPL(mi_dflt_get_bwmon_enable);

void mi_dflt_set_bwmon_enable(int on)
{
	WRITE_ONCE(dflt_bwmon_enable, !!on);
}
EXPORT_SYMBOL_GPL(mi_dflt_set_bwmon_enable);

bool mi_dflt_get_bwmon_sample_start(int hw)
{
	return (unsigned int)hw < ARRAY_SIZE(sampling) && READ_ONCE(sampling[hw]);
}
EXPORT_SYMBOL_GPL(mi_dflt_get_bwmon_sample_start);

void mi_dflt_set_bwmon_sample_start(int hw, bool on)
{
	if ((unsigned int)hw < ARRAY_SIZE(sampling))
		WRITE_ONCE(sampling[hw], on);
}
EXPORT_SYMBOL_GPL(mi_dflt_set_bwmon_sample_start);

void mi_dflt_bwmon_update_cur_freq_hook(u32 ib, int hw)
{
	if ((unsigned int)hw < ARRAY_SIZE(bandwidth))
		WRITE_ONCE(bandwidth[hw], ib);
}
EXPORT_SYMBOL_GPL(mi_dflt_bwmon_update_cur_freq_hook);

void mi_dflt_process_raw_ctrs_hook(int cpu, u64 cycles, u64 stalls)
{
	struct counters *c;

	if ((unsigned int)cpu >= nr_cpu_ids || !cpu_possible(cpu))
		return;
	c = per_cpu_ptr(&counts, cpu);
	WRITE_ONCE(c->cycles, cycles);
	WRITE_ONCE(c->stalled, stalls);
}
EXPORT_SYMBOL_GPL(mi_dflt_process_raw_ctrs_hook);

void mi_dflt_calculate_dflt_lantancy_hook(int hw, int cpu, s64 us,
					  u64 instructions, u64 misses, u64 cycles)
{
	struct counters *c;

	if ((unsigned int)hw >= 2 || (unsigned int)cpu >= nr_cpu_ids ||
	    !cpu_possible(cpu) || us <= 0)
		return;
	c = per_cpu_ptr(&counts, cpu);
	WRITE_ONCE(c->instructions[hw], instructions);
	WRITE_ONCE(c->misses[hw], misses);
	WRITE_ONCE(c->rate[hw], min_t(u64, cycles / us, U32_MAX));
}
EXPORT_SYMBOL_GPL(mi_dflt_calculate_dflt_lantancy_hook);

void mi_dflt_calculate_mon_sampling_freq_hook(cpumask_t cpus, int hw)
{
	unsigned int cpu, peak = 0;

	if ((unsigned int)hw >= 2)
		return;
	for_each_cpu_and(cpu, &cpus, cpu_possible_mask)
		peak = max(peak, READ_ONCE(per_cpu(counts, cpu).rate[hw]));
	WRITE_ONCE(peak_mhz[hw], peak);
}
EXPORT_SYMBOL_GPL(mi_dflt_calculate_mon_sampling_freq_hook);

void mi_dflt_update_memlat_fp_vote_hook(struct dcvs_freq *votes, int group)
{
	if (votes && (unsigned int)group < ARRAY_SIZE(observed_ib))
		WRITE_ONCE(observed_ib[group], votes[group].ib);
}
EXPORT_SYMBOL_GPL(mi_dflt_update_memlat_fp_vote_hook);

/* Registration/removal are process-context operations. The callbacks are
 * called only during a read, and must not unregister themselves.
 */
void register_mi_dflt_bw_update_cb(mi_dflt_bw_update_cb cb)
{
	mutex_lock(&sample_lock);
	bw_cb = cb;
	mutex_unlock(&sample_lock);
}
EXPORT_SYMBOL_GPL(register_mi_dflt_bw_update_cb);

void unregister_mi_dflt_bw_update_cb(void)
{
	register_mi_dflt_bw_update_cb(NULL);
}
EXPORT_SYMBOL_GPL(unregister_mi_dflt_bw_update_cb);

void register_mi_dflt_lat_update_cb(mi_dflt_lat_update_cb cb, struct hrtimer *timer,
				   mi_dflt_lat_cal_cb calc)
{
	mutex_lock(&sample_lock);
	lat_cb = cb;
	cal_cb = calc;
	mutex_unlock(&sample_lock);
}
EXPORT_SYMBOL_GPL(register_mi_dflt_lat_update_cb);

void unregister_mi_dflt_lat_update_cb(void)
{
	register_mi_dflt_lat_update_cb(NULL, NULL, NULL);
}
EXPORT_SYMBOL_GPL(unregister_mi_dflt_lat_update_cb);

static void store_gpu(unsigned int n, u64 total, u64 busy, u64 ram, u64 wait)
{
	unsigned long flags;
	struct gflt_load_info v = {};

	spin_lock_irqsave(&frame_lock, flags);
	if (gflt_enable && mhz && time_before(jiffies, valid_until))
		v = (struct gflt_load_info){ total, busy, ram / mhz, wait / mhz };
	gpu[n] = v;
	spin_unlock_irqrestore(&frame_lock, flags);
}

static struct gflt_load_info load_gpu(int n)
{
	unsigned long flags;
	struct gflt_load_info v = {};

	spin_lock_irqsave(&frame_lock, flags);
	if (mhz && time_before(jiffies, valid_until))
		v = gpu[n];
	spin_unlock_irqrestore(&frame_lock, flags);
	return v;
}

void set_adreno_gflt_load(u64 t, u64 b, u64 r, u64 w)
{
	store_gpu(0, t, b, r, w);
}
EXPORT_SYMBOL_GPL(set_adreno_gflt_load);

void set_gpubw_gflt_load(u64 t, u64 b, u64 r, u64 w)
{
	store_gpu(1, t, b, r, w);
}
EXPORT_SYMBOL_GPL(set_gpubw_gflt_load);

struct gflt_load_info get_adreno_gflt_load(void)
{
	return load_gpu(0);
}
EXPORT_SYMBOL_GPL(get_adreno_gflt_load);

struct gflt_load_info get_gpubw_gflt_load(void)
{
	return load_gpu(1);
}
EXPORT_SYMBOL_GPL(get_gpubw_gflt_load);

u64 gpu_load_calibration(void)
{
	return calibrated(load_gpu(0), gflt_wait_threshold);
}
EXPORT_SYMBOL_GPL(gpu_load_calibration);

u64 gpubw_load_calibration(void)
{
	return calibrated(load_gpu(1), gflt_wait_threshold);
}
EXPORT_SYMBOL_GPL(gpubw_load_calibration);

static int show(struct seq_file *m, void *unused)
{
	struct ddr_freq_residency now[ARRAY_SIZE(prev)] = {};
	struct qcom_pmu_data pmu;
	unsigned long flags;
	int n, cpu;
	u32 rate = 0;

	mutex_lock(&sample_lock);
	n = ddr_stats_get_residency(ARRAY_SIZE(now), now);
	if (n > 0 && n <= ARRAY_SIZE(now)) {
		if (prev_count == n)
			rate = residency_mhz(prev, now, n);
		memcpy(prev, now, sizeof(prev));
		prev_count = n;
	} else {
		prev_count = 0;
	}
	seq_printf(m, "ddr_entries %d\ninterval_mhz %u\ngpu_us %llu\ngpubw_us %llu\n",
		   n, rate, gpu_load_calibration(), gpubw_load_calibration());
	spin_lock_irqsave(&frame_lock, flags);
	mhz = rate;
	valid_until = jiffies + HZ;
	memset(gpu, 0, sizeof(gpu));
	spin_unlock_irqrestore(&frame_lock, flags);
	if (mi_dflt_get_bwmon_enable() && bw_cb)
		bw_cb();
	if (mi_dflt_get_latency_enable()) {
		for_each_online_cpu(cpu) {
			struct counters *c = per_cpu_ptr(&counts, cpu);

			memset(&pmu, 0, sizeof(pmu));
			if (qcom_pmu_read_all(cpu, &pmu) || pmu.num_evs > QCOM_PMU_MAX_EVS)
				continue;
			if (lat_cb)
				lat_cb(cpu, ktime_get(), &pmu);
			seq_printf(m, "cpu%d events %u cycles %llu stalls %llu inst %llu miss %llu\n",
				   cpu, pmu.num_evs, READ_ONCE(c->cycles), READ_ONCE(c->stalled),
				   READ_ONCE(c->instructions[0]), READ_ONCE(c->misses[0]));
		}
		if (cal_cb)
			cal_cb();
	}
	for (n = 0; n < 2; n++)
		seq_printf(m, "group%d bw %u observed_ib %u peak_mhz %u\n", n,
			   READ_ONCE(bandwidth[n]), READ_ONCE(observed_ib[n]), READ_ONCE(peak_mhz[n]));
	mutex_unlock(&sample_lock);
	return 0;
}

static int __init mist_init(void)
{
	if (gflt_wait_threshold > 100 || (unsigned int)dflt_latency_requested > 1 ||
	    (unsigned int)dflt_bwmon_enable > 1 || gflt_enable > 1)
		return -EINVAL;
	dflt_latency_enable = dflt_latency_requested;
	entry = proc_create_single("mist_sample", 0400, NULL, show);
	return entry ? 0 : -ENOMEM;
}

static void __exit mist_exit(void)
{
	proc_remove(entry);
}

module_init(mist_init);
module_exit(mist_exit);
MODULE_DESCRIPTION("Annibale MIST DDR, PMU and GPU sampling, no active votes");
MODULE_LICENSE("GPL");
