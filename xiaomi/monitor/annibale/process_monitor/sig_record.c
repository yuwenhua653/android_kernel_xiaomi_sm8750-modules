// SPDX-License-Identifier: GPL-2.0-only
/* Adapted from klarnet2009/dada-closed-modules, reconstructed/process_monitor. */
#include <linux/cred.h>
#include <linux/signal.h>
#include <linux/timekeeping.h>
#include <trace/hooks/signal.h>
#include "process_monitor.h"

#define SIG_HISTORY_MAX 50

struct signal_record {
	time64_t time;
	unsigned int sig;
	pid_t killer_pid, killer_tgid, victim_pid, victim_tgid;
	uid_t killer_uid, victim_uid;
	char killer_comm[TASK_COMM_LEN], victim_comm[TASK_COMM_LEN];
};

struct signal_history {
	unsigned int next, count;
	struct signal_record rec[SIG_HISTORY_MAX];
};

static const char * const sig_tab[] = {
	"NULL", "SIGHUP", "SIGINT", "SIGQUIT", "SIGILL", "SIGTRAP", "SIGABRT", "SIGBUS",
	"SIGFPE", "SIGKILL", "SIGUSR1", "SIGSEGV", "SIGUSR2", "SIGPIPE", "SIGALRM", "SIGTERM",
	"SIGSTKFLT", "SIGCHLD", "SIGCONT", "SIGSTOP", "SIGTSTP", "SIGTTIN", "SIGTTOU", "SIGURG",
	"SIGXCPU", "SIGXFSZ", "SIGVTALRM", "SIGPROF", "SIGWINCH", "SIGIO", "SIGPWR", "SIGSYS",
};

static unsigned long sig_map = BIT(SIGKILL) | BIT(SIGSTOP);
static DEFINE_SPINLOCK(history_lock);
static struct signal_history history;

static void record_signal(void *unused, int sig, struct task_struct *killer,
			  struct task_struct *dst)
{
	struct signal_record rec = {};
	unsigned long flags;
	struct timespec64 now;

	if (!killer || !dst || sig <= 0 || sig >= ARRAY_SIZE(sig_tab) ||
	    !(READ_ONCE(sig_map) & BIT(sig)) || task_pid_nr(killer) < 2)
		return;
	ktime_get_coarse_real_ts64(&now);
	rec.time = now.tv_sec;
	rec.sig = sig;
	rec.killer_pid = task_pid_nr(killer);
	rec.killer_tgid = task_tgid_nr(killer);
	rec.killer_uid = __kuid_val(task_uid(killer));
	rec.victim_pid = task_pid_nr(dst);
	rec.victim_tgid = task_tgid_nr(dst);
	rec.victim_uid = __kuid_val(task_uid(dst));
	pm_comm(rec.killer_comm, killer);
	pm_comm(rec.victim_comm, dst);
	spin_lock_irqsave(&history_lock, flags);
	history.rec[history.next] = rec;
	history.next = (history.next + 1) % SIG_HISTORY_MAX;
	if (history.count < SIG_HISTORY_MAX)
		history.count++;
	spin_unlock_irqrestore(&history_lock, flags);
}

static int sig_history_show(struct seq_file *m, void *unused)
{
	struct signal_history *snap;
	unsigned int first, i;
	unsigned long flags;

	snap = kmalloc(sizeof(*snap), GFP_KERNEL);
	if (!snap)
		return -ENOMEM;
	spin_lock_irqsave(&history_lock, flags);
	*snap = history;
	spin_unlock_irqrestore(&history_lock, flags);
	first = (snap->next + SIG_HISTORY_MAX - snap->count) % SIG_HISTORY_MAX;
	seq_printf(m, "#%-3s  %-9s       %-15s %-5s %-5s %-5s       %-15s %-5s %-5s %-5s      %s\n",
		   "NUM", "SIGNAL", "TASK_NAME", "PID", "TID", "UID",
		   "TASK_NAME", "PID", "TID", "UID", "TIME");
	for (i = 0; i < snap->count; i++) {
		struct signal_record *r = &snap->rec[(first + i) % SIG_HISTORY_MAX];
		struct tm tm;

		time64_to_tm(r->time, 8 * 3600, &tm);
		seq_printf(m, "#%-3u  %-9s from [%-15s(%-5u,%-5u,%-5u)] to "
			   "[%-15s(%-5u,%-5u,%-5u)] at %02d:%02d:%02d %02d-%02d\n",
			   i, sig_tab[r->sig], r->killer_comm, r->killer_pid,
			   r->killer_tgid, r->killer_uid, r->victim_comm, r->victim_pid,
			   r->victim_tgid, r->victim_uid, tm.tm_hour, tm.tm_min, tm.tm_sec,
			   tm.tm_mon + 1, tm.tm_mday);
	}
	kfree(snap);
	return 0;
}

static int monitor_list_show(struct seq_file *m, void *unused)
{
	unsigned long mask = READ_ONCE(sig_map);
	bool first = true;
	int i;

	for (i = 1; i < ARRAY_SIZE(sig_tab); i++) {
		if (!(mask & BIT(i)))
			continue;
		if (!first)
			seq_putc(m, ',');
		seq_puts(m, sig_tab[i]);
		first = false;
	}
	seq_putc(m, '\n');
	return 0;
}

static int parse_signals(char *text, unsigned long *result)
{
	unsigned long mask = 0;
	char *token;

	while ((token = strsep(&text, ","))) {
		int i;

		token = strim(token);
		if (!*token)
			continue;
		for (i = 1; i < ARRAY_SIZE(sig_tab); i++)
			if (!strcmp(token, sig_tab[i]))
				break;
		if (i == ARRAY_SIZE(sig_tab))
			return -EINVAL;
		mask |= BIT(i);
	}
	if (!mask)
		return -EINVAL;
	*result = mask;
	return 0;
}

static ssize_t monitor_list_write(struct file *file, const char __user *buf,
				  size_t count, loff_t *pos)
{
	char *text = pm_user_string(buf, count);
	unsigned long mask;
	int ret;

	if (IS_ERR(text))
		return PTR_ERR(text);
	ret = parse_signals(text, &mask);
	kfree(text);
	if (ret)
		return ret;
	WRITE_ONCE(sig_map, mask);
	return count;
}

static int monitor_list_open(struct inode *inode, struct file *file)
{
	return single_open(file, monitor_list_show, NULL);
}

static const struct proc_ops monitor_ops = {
	.proc_open = monitor_list_open,
	.proc_read = seq_read,
	.proc_write = monitor_list_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

int init_signal_record(struct proc_dir_entry *parent)
{
	struct proc_dir_entry *dir = proc_mkdir("signal_record", parent);

	if (!dir || pm_set_group(proc_create_single("history", 0440, dir, sig_history_show)) ||
	    pm_set_group(proc_create("monitor_list", 0660, dir, &monitor_ops)))
		return -ENOMEM;
	return register_trace_android_vh_do_send_sig_info(record_signal, NULL);
}

void exit_signal_record(void)
{
	unregister_trace_android_vh_do_send_sig_info(record_signal, NULL);
	tracepoint_synchronize_unregister();
}
