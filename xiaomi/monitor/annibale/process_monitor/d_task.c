// SPDX-License-Identifier: GPL-2.0-only
/* Adapted from klarnet2009/dada-closed-modules, reconstructed/process_monitor. */
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/netlink.h>
#include <net/netlink.h>
#include <net/sock.h>
#include <trace/hooks/hung_task.h>
#include "process_monitor.h"

#define DTASK_MAX_ITEMS 20
#define DTASK_MAX_LINE 100
#define DTASK_LOG_SIZE 4096
#define NETLINK_DTASK 23
#define DTASK_REGISTER 0x4449

struct task_rule {
	char process[TASK_COMM_LEN];
	char thread[TASK_COMM_LEN];
	unsigned int timeout;
};

struct task_rules {
	unsigned int count;
	struct task_rule list[DTASK_MAX_ITEMS];
};

static DEFINE_MUTEX(config_lock);
static DEFINE_SPINLOCK(rules_lock);
static struct task_rules detect, ignore;
static struct sock *dtask_sock;
static atomic_t listener = ATOMIC_INIT(0);
static DEFINE_SPINLOCK(log_lock);
static char log_buf[DTASK_LOG_SIZE];
static unsigned int log_len, batch_start, event_index;

/* Parse into a temporary list so a malformed update never installs a prefix. */
static int parse_rule(char *line, struct task_rule *rule, bool exclusion)
{
	char *group = strsep(&line, ",");
	char *thread = strsep(&line, ",");
	int ret;

	group = strim(group);
	if (!thread && !exclusion)
		return -EINVAL;
	thread = thread ? strim(thread) : "";
	if ((!*group && !*thread) || strlen(group) >= TASK_COMM_LEN ||
	    strlen(thread) >= TASK_COMM_LEN)
		return -EINVAL;
	strscpy(rule->process, group, sizeof(rule->process));
	strscpy(rule->thread, thread, sizeof(rule->thread));
	if (!line)
		return exclusion ? 0 : -EINVAL;
	ret = kstrtouint(strim(line), 10, &rule->timeout);
	if (ret || !rule->timeout || rule->timeout > 120)
		return -EINVAL;
	return 0;
}

static int parse_rules(char *text, struct task_rules *rules, bool exclusion)
{
	char *line;
	bool first = true;

	while ((line = strsep(&text, "\n"))) {
		int ret;

		line = strim(line);
		if (!*line)
			continue;
		if (first) {
			first = false;
			if (!strcmp(line, "addition"))
				continue;
			memset(rules, 0, sizeof(*rules));
			if (!strcmp(line, "clean"))
				return text && *strim(text) ? -EINVAL : 0;
		}
		if (rules->count == DTASK_MAX_ITEMS)
			return -ENOSPC;
		if (strlen(line) >= DTASK_MAX_LINE)
			return -EINVAL;
		ret = parse_rule(line, &rules->list[rules->count], exclusion);
		if (ret)
			return ret;
		rules->count++;
	}
	return first ? -EINVAL : 0;
}

static int rules_show(struct seq_file *m, void *unused)
{
	struct task_rules *rules = m->private;
	unsigned int i;

	mutex_lock(&config_lock);
	for (i = 0; i < rules->count; i++) {
		struct task_rule *r = &rules->list[i];

		seq_printf(m, "%s,%s", r->process, r->thread);
		if (r->timeout)
			seq_printf(m, ",%u", r->timeout);
		seq_putc(m, '\n');
	}
	mutex_unlock(&config_lock);
	return 0;
}

static ssize_t rules_write(struct file *file, const char __user *buf,
			   size_t count, loff_t *pos)
{
	struct task_rules *rules = pde_data(file_inode(file));
	struct task_rules next;
	char *text = pm_user_string(buf, count);
	int ret;

	if (IS_ERR(text))
		return PTR_ERR(text);
	mutex_lock(&config_lock);
	next = *rules;
	ret = parse_rules(text, &next, rules == &ignore);
	if (!ret) {
		spin_lock(&rules_lock);
		*rules = next;
		spin_unlock(&rules_lock);
	}
	mutex_unlock(&config_lock);
	kfree(text);
	if (ret)
		return ret;
	return count;
}

static int rules_open(struct inode *inode, struct file *file)
{
	return single_open(file, rules_show, pde_data(inode));
}

static const struct proc_ops rules_ops = {
	.proc_open = rules_open,
	.proc_read = seq_read,
	.proc_write = rules_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static const struct task_rule *find_rule(const struct task_rules *rules,
					 const char *process, const char *thread)
{
	unsigned int i;

	for (i = 0; i < rules->count; i++) {
		const struct task_rule *r = &rules->list[i];

		if ((r->process[0] && str_has_prefix(process, r->process)) ||
		    (r->thread[0] && str_has_prefix(thread, r->thread)))
			return r;
	}
	return NULL;
}

/* Observe the native watchdog's counters. Never modify need_check, scheduler
 * accounting, or the kernel's configured hung-task policy.
 */
static void check_task(void *unused, struct task_struct *t, unsigned long timeout,
		       bool *need_check)
{
	unsigned int state = READ_ONCE(t->__state);
	char group[TASK_COMM_LEN], name[TASK_COMM_LEN], line[160];
	unsigned long switches, elapsed;
	const struct task_rule *rule;
	unsigned int seconds, len;
	bool full;

	if ((state & (TASK_UNINTERRUPTIBLE | TASK_WAKEKILL | TASK_NOLOAD | TASK_FROZEN))
	    != TASK_UNINTERRUPTIBLE || (READ_ONCE(t->flags) & PF_KTHREAD))
		return;
	switches = READ_ONCE(t->nvcsw) + READ_ONCE(t->nivcsw);
	if (!switches || switches != READ_ONCE(t->last_switch_count))
		return;
	pm_comm(group, t->group_leader);
	pm_comm(name, t);
	spin_lock(&rules_lock);
	rule = find_rule(&detect, group, name);
	seconds = rule && !find_rule(&ignore, group, name) ? rule->timeout : 0;
	spin_unlock(&rules_lock);
	if (!seconds)
		return;
	elapsed = jiffies - READ_ONCE(t->last_switch_time);
	if (elapsed < seconds * HZ / 2)
		return;
	full = elapsed >= seconds * HZ;
	spin_lock(&log_lock);
	len = scnprintf(line, sizeof(line),
			" ######## Index %u task:%s PID:%d event:%s(%us) jiffies:%lu ########\n",
			event_index++, name, task_pid_nr(t), full ? "full-timeout" : "half-timeout",
			full ? seconds : seconds / 2, jiffies);
	if (log_len + len > sizeof(log_buf)) {
		log_len = 0;
		batch_start = 0;
	}
	memcpy(log_buf + log_len, line, len);
	log_len += len;
	spin_unlock(&log_lock);
}

static int get_log_show(struct seq_file *m, void *unused)
{
	char *copy = kmalloc(sizeof(log_buf), GFP_KERNEL);
	unsigned int len;

	if (!copy)
		return -ENOMEM;
	spin_lock(&log_lock);
	len = log_len;
	memcpy(copy, log_buf, len);
	spin_unlock(&log_lock);
	seq_write(m, copy, len);
	kfree(copy);
	return 0;
}

static void check_task_total(void *unused, void *unused2)
{
	u32 port = atomic_read(&listener);
	struct sk_buff *skb;
	struct nlmsghdr *nlh;
	unsigned int len;

	if (!port)
		return;
	spin_lock(&log_lock);
	len = log_len - batch_start;
	if (!len)
		goto unlock;
	skb = nlmsg_new(len, GFP_ATOMIC);
	if (!skb)
		goto unlock;
	nlh = nlmsg_put(skb, 0, 0, NETLINK_DTASK, len, 0);
	if (!nlh) {
		kfree_skb(skb);
		goto unlock;
	}
	memcpy(nlmsg_data(nlh), log_buf + batch_start, len);
	batch_start = log_len;
	spin_unlock(&log_lock);
	nlmsg_unicast(dtask_sock, skb, port);
	return;
unlock:
	spin_unlock(&log_lock);
}

static void dtask_recv_nl(struct sk_buff *skb)
{
	uid_t uid = __kuid_val(NETLINK_CREDS(skb)->uid);
	struct nlmsghdr *nlh;
	u32 from = NETLINK_CB(skb).portid;

	if ((uid != 0 && uid != 1000) || !from || skb->len > DTASK_LOG_SIZE ||
	    !pskb_may_pull(skb, NLMSG_HDRLEN))
		return;
	nlh = nlmsg_hdr(skb);
	if (!nlmsg_ok(nlh, skb->len) || nlh->nlmsg_flags != DTASK_REGISTER)
		return;
	atomic_set(&listener, from);
}

static int dtask_release(struct notifier_block *nb, unsigned long event, void *ptr)
{
	struct netlink_notify *n = ptr;

	if (event != NETLINK_URELEASE || n->protocol != NETLINK_DTASK ||
	    n->net != &init_net)
		return NOTIFY_DONE;
	atomic_cmpxchg(&listener, n->portid, 0);
	return NOTIFY_OK;
}

static struct notifier_block close_nb = {
	.notifier_call = dtask_release,
};

int init_d_task(struct proc_dir_entry *parent)
{
	struct netlink_kernel_cfg cfg = { .input = dtask_recv_nl };
	struct proc_dir_entry *dir = proc_mkdir("D_task", parent);
	int ret;

	if (!dir || pm_set_group(proc_create_data("detect_list", 0660, dir, &rules_ops, &detect)) ||
	    pm_set_group(proc_create_data("ignore_list", 0660, dir, &rules_ops, &ignore)) ||
	    pm_set_group(proc_create_single("get_log", 0440, dir, get_log_show)))
		return -ENOMEM;

	ret = netlink_register_notifier(&close_nb);
	if (ret)
		return ret;
	dtask_sock = netlink_kernel_create(&init_net, NETLINK_DTASK, &cfg);
	if (!dtask_sock) {
		ret = -EADDRINUSE;
		goto err_notifier;
	}
	ret = register_trace_android_vh_check_uninterruptible_tasks(check_task, NULL);
	if (ret)
		goto err_sock;
	ret = register_trace_android_vh_check_uninterruptible_tasks_dn(check_task_total, NULL);
	if (!ret)
		return 0;
	unregister_trace_android_vh_check_uninterruptible_tasks(check_task, NULL);
	tracepoint_synchronize_unregister();
err_sock:
	netlink_kernel_release(dtask_sock);
err_notifier:
	netlink_unregister_notifier(&close_nb);
	return ret;
}

void exit_d_task(void)
{
	unregister_trace_android_vh_check_uninterruptible_tasks_dn(check_task_total, NULL);
	unregister_trace_android_vh_check_uninterruptible_tasks(check_task, NULL);
	tracepoint_synchronize_unregister();
	netlink_kernel_release(dtask_sock);
	netlink_unregister_notifier(&close_nb);
}
