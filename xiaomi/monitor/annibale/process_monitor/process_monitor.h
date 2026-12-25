/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_PM_H
#define ANNIBALE_PM_H

#include <linux/proc_fs.h>
#include <linux/sched.h>
#include <linux/seq_file.h>
#include <linux/slab.h>

#define PM_INPUT_MAX 511

int init_signal_record(struct proc_dir_entry *parent);
void exit_signal_record(void);
int init_d_task(struct proc_dir_entry *parent);
void exit_d_task(void);
char *pm_user_string(const char __user *buf, size_t count);

/* These records contain task identities. Limit access to root and the
 * Android system group, including on systems without vendor SELinux rules.
 */
static inline int pm_set_group(struct proc_dir_entry *entry)
{
	if (!entry)
		return -ENOMEM;
	proc_set_user(entry, GLOBAL_ROOT_UID, KGIDT_INIT(1000));
	return 0;
}

/* Like the scheduler's diagnostic output, tolerate a concurrent rename.
 * Never wait for an observed task's alloc_lock in a tracepoint callback.
 */
static inline void pm_comm(char *dst, struct task_struct *task)
{
	unsigned int i;

	for (i = 0; i < TASK_COMM_LEN - 1; i++) {
		char c = READ_ONCE(task->comm[i]);

		if (!c)
			break;
		dst[i] = c == '\n' || c == '\r' ? ' ' : c;
	}
	dst[i] = '\0';
}

#endif
