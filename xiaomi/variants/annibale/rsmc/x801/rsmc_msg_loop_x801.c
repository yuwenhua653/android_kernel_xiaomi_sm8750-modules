//#include <securec.h>

//#include <cetc_platform/log/cetc_log.h>
#include "rsmc_stdlib_s.h"
#include <linux/errno.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/kthread.h>
#include <linux/list.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/netlink.h>
#include <linux/of.h>
#include <linux/printk.h>
#include <linux/semaphore.h>
#include <linux/skbuff.h>
#include <linux/time.h>
#include <linux/timer.h>
#include <net/sock.h>
#include <net/netlink.h>
#include <uapi/linux/netlink.h>
#include <linux/genetlink.h>
#include <net/genetlink.h>

#include "../module_type.h"
#include "rsmc_msg_loop_x801.h"
#include "rsmc_spi_x801.h"
#include "rsmc_device_x801.h"

#ifdef CETCLOG_TAG
#undef CETCLOG_TAG
#endif
#define CETCLOG_TAG RSMC_MSG_LOOP

MODULE_LICENSE("GPL");

int rsmc_netlink_recv(struct sk_buff *__skb, struct genl_info *info);

enum channel_status {
	NETLINK_MSG_LOOP_EXIT = 0,
	NETLINK_MSG_LOOP_INIT,
};

#ifdef NETLINK_RSMC
#undef NETLINK_RSMC
#endif
#define NETLINK_RSMC 43

#define RSMC_HEART_BEAT_TIMEOUT msecs_to_jiffies(5000)
#define RSMC_SOC_HEART_BEAT_TIMEOUT msecs_to_jiffies(5000)
#define RSMC_SOC_SEND_HEART_INTERVAL msecs_to_jiffies(2000)
#define MAX_BIN_LEN 100

#define DTS_NODE_CETC_RSMC "xiaomi_rsmc"
#define DTS_PROP_RSMC_ENABLE "rsmc_enable"

static DEFINE_MUTEX(g_recv_mtx);
static DEFINE_MUTEX(g_send_mtx);

/* module IDs defined for each module */
enum install_model {
	RSMC_DEVICE = 0,
	MODEL_NUM,
};

#define MAX_NOR_MSG_LEN 100
#define MAX_FST_MSG_LEN 50
#define MAX_SPI_TRANS_MSG_LEN 50

/* The context of the message handle */
struct handle_ctx {
	/* Netlink socket fd */
	struct sock *nlfd;

	/* Save user space progress pid when user space netlink registering. */
	unsigned int native_pid;

	/* Tasks for send messages. */
	struct task_struct *up_task;

	/* Tasks for receive messages. */
	struct task_struct *dn_task;

	/* Channel status */
	int chan_state;

	/* Semaphore of the message sent */
	struct semaphore up_sema;

	spinlock_t up_lock;

	struct semaphore dn_inter_sema;

	spinlock_t dn_inter_lock;

	spinlock_t dn_spi_lock;

	/* Message processing callback functions */
	msg_process *mod_cb[MODEL_NUM];

	struct timer_list heartbeat_timer;

	volatile unsigned long native_jiffies;

	volatile unsigned long soc_rx_jiffies;

	volatile unsigned long soc_tx_jiffies;

	volatile bool heartbeat_running;

	volatile struct list_head *dn_inter_list[MAX_NOR_MSG_LEN + 4]; // add buffer 4

	volatile int dn_inter_end;

	volatile int dn_inter_start;

	/* Message send to x801 */
	volatile struct list_head *dn_spi_list[MAX_NOR_MSG_LEN + 4]; // add buffer 4

	volatile int dn_spi_end;

	volatile int dn_spi_start;

	volatile struct list_head *up_list[MAX_NOR_MSG_LEN + 4]; // add buffer 4

	volatile int up_end;

	volatile int up_start;
};

static struct handle_ctx g_nl_ctx = {0};

/* mesage map entry index */
enum map_index {
	MAP_KEY_INDEX = 0,
	MAP_VALUE_INDEX,
	MAP_ENTITY_NUM,
};

struct model_map {
	enum install_model model;
	model_reg *reg;
	model_unreg *unreg;
};

const static struct model_map module_init_map[MODEL_NUM] = {
	{RSMC_DEVICE, rsmc_device_reg_x801, rsmc_device_unreg_x801},
};

/* Message mapping table for external modules */
const static u16 cmd_module_map[][MAP_ENTITY_NUM] = {
	{CMD_DN_INIT_REQ, RSMC_DEVICE},
	{CMD_DN_ANY_REQ, RSMC_DEVICE},
	{CMD_DN_DTX_REQ, RSMC_DEVICE},
	{CMD_INTER_INIT_REQ, RSMC_DEVICE},
	{CMD_INTER_HB_TIMER_REQ, RSMC_DEVICE},
	{CMD_INTER_START_SPI_TIMER, RSMC_DEVICE},
	{CMD_INTER_STOP_SPI_TIMER, RSMC_DEVICE},
	{CMD_INTER_WAIT_STA_TIMEOUT, RSMC_DEVICE},
};

struct genl_ops rsmc_genl_ops = {
	.cmd = 1, //generic netlink对应command
	.flags = GENL_ADMIN_PERM,
	.doit = rsmc_netlink_recv,
	.dumpit = NULL,
};

static struct genl_family rsmc_genl_family = {
	.module = THIS_MODULE,
	.id = 0, //指定由系统分配id
	.hdrsize = 0,
	.name = "rsmcgenl", //指定family name
	.version = 1,
	.maxattr = 4, //指定attibute最大数量
	.ops = &rsmc_genl_ops,
	.n_ops = 1,
        .resv_start_op = 2
};

u32 get_rsmc_spi_status(void)
{
	u32 status = get_spi_status();
	return status;
}

/* The timer and task paths share these queues. Protect producers, consumers
 * and purges with the same lock and reject a full queue before replacing data.
 */
static bool rsmc_queue(struct msg_head *msg, volatile struct list_head **queue,
		       volatile int *start, volatile int *end, spinlock_t *lock)
{
	struct msg_entity *p;
	int next;

	if (!msg || msg->len < sizeof(*msg) ||
	    READ_ONCE(g_nl_ctx.chan_state) != NETLINK_MSG_LOOP_INIT)
		return false;
	p = kmalloc(offsetof(struct msg_entity, msg) + msg->len, GFP_ATOMIC);
	if (!p)
		return false;
	memcpy((char *)p + offsetof(struct msg_entity, msg), msg, msg->len);
	spin_lock_bh(lock);
	next = (*end + 1) % MAX_NOR_MSG_LEN;
	if (next == *start) {
		spin_unlock_bh(lock);
		kfree(p);
		return false;
	}
	queue[*end] = &p->head;
	*end = next;
	spin_unlock_bh(lock);
	return true;
}

void rsmc_nl_up_msg_notify(struct msg_head *msg)
{
	if (rsmc_queue(msg, g_nl_ctx.up_list, &g_nl_ctx.up_start,
		       &g_nl_ctx.up_end, &g_nl_ctx.up_lock))
		up(&g_nl_ctx.up_sema);
}

void rsmc_nl_dn_msg_notify_spi(struct msg_head *msg)
{
	if (rsmc_queue(msg, g_nl_ctx.dn_spi_list, &g_nl_ctx.dn_spi_start,
		       &g_nl_ctx.dn_spi_end, &g_nl_ctx.dn_spi_lock))
		up_spi_sema();
}

void rsmc_nl_dn_msg_notify_inter_nonblock(struct msg_head *msg)
{
	if (rsmc_queue(msg, g_nl_ctx.dn_inter_list, &g_nl_ctx.dn_inter_start,
		       &g_nl_ctx.dn_inter_end, &g_nl_ctx.dn_inter_lock))
		up(&g_nl_ctx.dn_inter_sema);
}

static void rsmc_clear(volatile struct list_head **queue, volatile int *start,
		       volatile int *end, spinlock_t *lock)
{
	int i;

	spin_lock_bh(lock);
	for (i = 0; i < MAX_NOR_MSG_LEN; i++) {
		kfree((void *)queue[i]);
		queue[i] = NULL;
	}
	*start = *end = 0;
	spin_unlock_bh(lock);
}

void rsmc_clear_dn_inter_msg_list(void)
{
	rsmc_clear(g_nl_ctx.dn_inter_list, &g_nl_ctx.dn_inter_start,
		   &g_nl_ctx.dn_inter_end, &g_nl_ctx.dn_inter_lock);
}

void rsmc_clear_dn_spi_msg_list(void)
{
	rsmc_clear(g_nl_ctx.dn_spi_list, &g_nl_ctx.dn_spi_start,
		   &g_nl_ctx.dn_spi_end, &g_nl_ctx.dn_spi_lock);
}

void rsmc_process_cmd_x801(struct msg_head *cmd)
{
	int i;

	if (cmd == NULL)
		return;
	printk(KERN_INFO"%s: enter, type:%d,module:%d",
		__func__, cmd->type, cmd->module);

	if (cmd->module != MODULE_TYPE_KNL) {
		printk(KERN_ERR"%s: module not kernel %d", __func__, cmd->module);
		return;
	}
	for (i = 0; i < sizeof(cmd_module_map) / (sizeof(u16) * MAP_ENTITY_NUM); i++) {
		if (cmd_module_map[i][MAP_KEY_INDEX] != cmd->type)
			continue;
		if (g_nl_ctx.mod_cb[cmd_module_map[i][MAP_VALUE_INDEX]] == NULL)
			break;
		g_nl_ctx.mod_cb[cmd_module_map[i][MAP_VALUE_INDEX]](cmd);
		break;
	}

	printk(KERN_INFO"%s: exit", __func__);
}

static char get_crc(char *data, int len)
{
	int i;
	char crc = 0;
	for (i = 0; i < len; i++)
		crc ^= data[i];
	return crc;
}

static void send_heartbeat_to_chip(void)
{
	char cmd[MAX_BIN_LEN] = {0};
	struct any_msg hrt_msg = {0};
	int cmd_len, len;

	printk(KERN_INFO"%s: enter", __func__);
	hrt_msg.head.type = CMD_DN_ANY_REQ;
	hrt_msg.head.module = MODULE_TYPE_KNL;
	hrt_msg.head.len = sizeof(struct any_msg);
	cmd_len =sprintf(cmd, "HRT,%u", jiffies_to_msecs(jiffies));
	len = sprintf(hrt_msg.data, "$%s*%.2x\r\n", cmd, get_crc(cmd, cmd_len));
	if (len <= 0) {
		printk(KERN_INFO"%s: sprintf fail", __func__);
		return;
	}
	rsmc_nl_dn_msg_notify_spi((struct msg_head *)&hrt_msg);
}

void send_up_soc_err(void)
{
	struct any_msg up_msg = {0};
	up_msg.head.type = CMD_UP_SOC_ERR_IND;
	up_msg.head.module = MODULE_TYPE_CTRL;
	up_msg.head.len = sizeof(struct any_msg);
	send_msg_to_ctrl_x801((struct msg_head *)&up_msg);
}

static void rsmc_heartbeat_process(void)
{
	printk(KERN_INFO"%s: heartbeat", __func__);
	g_nl_ctx.native_jiffies = (unsigned long)jiffies;
}

static void rsmc_heartbeat_callback(struct timer_list *t)
{
	if (!g_nl_ctx.heartbeat_running)
		return;
	if (jiffies - g_nl_ctx.native_jiffies > RSMC_HEART_BEAT_TIMEOUT) {
		struct enable_msg msg = {0};
		msg.head.type = CMD_INTER_INIT_REQ;
		msg.head.module = MODULE_TYPE_KNL;
		msg.head.len = sizeof(struct enable_msg);
		msg.status = 0;
		printk(KERN_INFO"%s: native heartbeat lost disable device", __func__);
		rsmc_clear_dn_inter_msg_list();
		rsmc_clear_dn_spi_msg_list();
		rsmc_nl_dn_msg_notify_inter_nonblock((struct msg_head *)&msg);
	} else if (jiffies - g_nl_ctx.soc_rx_jiffies > RSMC_SOC_HEART_BEAT_TIMEOUT) {
		printk(KERN_INFO"%s: x801 heartbeat lost report soc err", __func__);
		send_up_soc_err();
	} else {
		struct msg_head msg = {0};
		msg.type = CMD_INTER_HB_TIMER_REQ;
		msg.module = MODULE_TYPE_KNL;
		msg.len = sizeof(struct msg_head);
		rsmc_nl_dn_msg_notify_inter_nonblock((struct msg_head *)&msg);
	}
}

void rsmc_start_heartbeat_x801(void)
{
	if (g_nl_ctx.heartbeat_running) {
		del_timer_sync(&g_nl_ctx.heartbeat_timer);
	} else {
		g_nl_ctx.heartbeat_running = true;
		rsmc_heartbeat_process();
	}
	timer_setup(&g_nl_ctx.heartbeat_timer,
		rsmc_heartbeat_callback,
		TIMER_IRQSAFE);
	g_nl_ctx.heartbeat_timer.expires = jiffies + HZ;
	add_timer(&g_nl_ctx.heartbeat_timer);
	printk(KERN_INFO"%s", __func__);
	if (jiffies - g_nl_ctx.soc_tx_jiffies > RSMC_SOC_SEND_HEART_INTERVAL)
		send_heartbeat_to_chip();
}

void rsmc_stop_heartbeat_x801(void)
{
	if (g_nl_ctx.heartbeat_running) {
		del_timer_sync(&g_nl_ctx.heartbeat_timer);
		g_nl_ctx.heartbeat_running = false;
	}
	printk(KERN_INFO"%s", __func__);
}

void rsmc_update_soc_rx_jiffies(void)
{
	printk(KERN_INFO"%s", __func__);
	g_nl_ctx.soc_rx_jiffies = (unsigned long)jiffies;
}

void rsmc_update_soc_tx_jiffies(void)
{
	printk(KERN_INFO"%s", __func__);
	g_nl_ctx.soc_tx_jiffies = (unsigned long)jiffies;
}

static int rsmc_user_request(struct nlattr *attr)
{
	struct msg_head *msg = nla_data(attr);
	struct enable_msg *init = (struct enable_msg *)msg;
	struct any_msg *any = (struct any_msg *)msg;
	struct dtx_msg *dtx = (struct dtx_msg *)msg;
	unsigned int len = nla_len(attr);

	if (len < sizeof(*msg) || msg->len != len || msg->module != MODULE_TYPE_KNL)
		return -EINVAL;
	switch (msg->type) {
	case CMD_DN_INIT_REQ:
		if (len < sizeof(*init) || init->status > 1)
			return -EINVAL;
		if (init->status && (!init->file_len || !init->data_block_len ||
		    init->data_block_len != len - sizeof(*init)))
			return -EINVAL;
		rsmc_nl_dn_msg_notify_inter_nonblock(msg);
		break;
	case CMD_DN_ANY_REQ:
		if (len != sizeof(*any) || !memchr(any->data, 0, sizeof(any->data)))
			return -EINVAL;
		rsmc_nl_dn_msg_notify_spi(msg);
		break;
	case CMD_DN_DTX_REQ:
		if (len != sizeof(*dtx) || !memchr(dtx->data, 0, sizeof(dtx->data)))
			return -EINVAL;
		rsmc_nl_dn_msg_notify_spi(msg);
		break;
	default:
		return -EINVAL;
	}
	return 0;
}

int rsmc_netlink_recv(struct sk_buff *skb, struct genl_info *info)
{
	struct nlattr *attr = genlmsg_data(info->genlhdr);
	int len = genlmsg_len(info->genlhdr);
	int ret = 0;

	if (READ_ONCE(g_nl_ctx.chan_state) != NETLINK_MSG_LOOP_INIT)
		return -ENODEV;
	if (!nla_ok(attr, len) || NLA_ALIGN(attr->nla_len) != len ||
	    !info->snd_portid)
		return -EINVAL;
	mutex_lock(&g_recv_mtx);
	if (attr->nla_type == NL_MSG_REG)
		WRITE_ONCE(g_nl_ctx.native_pid, info->snd_portid);
	else if (g_nl_ctx.native_pid != info->snd_portid)
		ret = -EACCES;
	else if (attr->nla_type == NL_MSG_HEARTBEAT)
		rsmc_heartbeat_process();
	else if (attr->nla_type == NL_MSG_REQ)
		ret = rsmc_user_request(attr);
	else
		ret = -EINVAL;
	mutex_unlock(&g_recv_mtx);
	return ret;
}

static struct msg_entity *rsmc_nl_dn_get_inter_msg(void)
{
	struct msg_entity *msg = NULL;
	int idx;

	spin_lock_bh(&g_nl_ctx.dn_inter_lock);
	if (g_nl_ctx.dn_inter_end == g_nl_ctx.dn_inter_start) {
		spin_unlock_bh(&g_nl_ctx.dn_inter_lock);
		return NULL;
	}
	idx = g_nl_ctx.dn_inter_start;
	if (idx >= MAX_NOR_MSG_LEN || idx < 0) {
		spin_unlock_bh(&g_nl_ctx.dn_inter_lock);
		printk(KERN_ERR"%s: idx error", __func__);
		return NULL;
	}
	if (g_nl_ctx.dn_inter_list[idx] == NULL) {
		printk(KERN_ERR"%s: list is null", __func__);
		msg = NULL;
	} else {
		msg = (struct msg_entity *)g_nl_ctx.dn_inter_list[idx];
		g_nl_ctx.dn_inter_list[idx] = NULL;
	}
	g_nl_ctx.dn_inter_start = (idx + 1) % MAX_NOR_MSG_LEN;
	spin_unlock_bh(&g_nl_ctx.dn_inter_lock);
	if (msg != NULL)
		printk(KERN_INFO"%s: msg id=%d", __func__, msg->msg.type);
	return msg;
}

struct msg_entity *rsmc_nl_dn_get_spi_msg(void)
{
	struct msg_entity *msg = NULL;
	int idx;

	spin_lock_bh(&g_nl_ctx.dn_spi_lock);
	if (g_nl_ctx.dn_spi_end == g_nl_ctx.dn_spi_start) {
		spin_unlock_bh(&g_nl_ctx.dn_spi_lock);
		return NULL;
	}
	idx = g_nl_ctx.dn_spi_start;
	if (idx >= MAX_NOR_MSG_LEN || idx < 0) {
		spin_unlock_bh(&g_nl_ctx.dn_spi_lock);
		printk(KERN_ERR"%s: idx error", __func__);
		return NULL;
	}
	if (g_nl_ctx.dn_spi_list[idx] == NULL) {
		printk(KERN_ERR"%s: list is null", __func__);
		msg = NULL;
	} else {
		msg = (struct msg_entity *)g_nl_ctx.dn_spi_list[idx];
		g_nl_ctx.dn_spi_list[idx] = NULL;
	}
	g_nl_ctx.dn_spi_start = (idx + 1) % MAX_NOR_MSG_LEN;
	spin_unlock_bh(&g_nl_ctx.dn_spi_lock);
	if (msg != NULL)
		printk(KERN_INFO"%s: msg id=%d", __func__, msg->msg.type);
	return msg;
}

static struct msg_entity *rsmc_nl_up_get_msg(void)
{
	struct msg_entity *msg = NULL;
	int idx;

	spin_lock_bh(&g_nl_ctx.up_lock);
	if (g_nl_ctx.up_end == g_nl_ctx.up_start) {
		spin_unlock_bh(&g_nl_ctx.up_lock);
		return NULL;
	}
	idx = g_nl_ctx.up_start;
	if (idx >= MAX_NOR_MSG_LEN || idx < 0) {
		spin_unlock_bh(&g_nl_ctx.up_lock);
		printk(KERN_ERR"%s: idx error", __func__);
		return NULL;
	}
	if (g_nl_ctx.up_list[idx] == NULL) {
		printk(KERN_ERR"%s: list is null", __func__);
		msg = NULL;
	} else {
		msg = (struct msg_entity *)g_nl_ctx.up_list[idx];
		g_nl_ctx.up_list[idx] = NULL;
	}
	g_nl_ctx.up_start = (idx + 1) % MAX_NOR_MSG_LEN;
	spin_unlock_bh(&g_nl_ctx.up_lock);
	if (msg != NULL)
		printk(KERN_INFO"%s: msg id=%d", __func__, msg->msg.type);
	return msg;
}

/* send a message to user space */
int rsmc_nl_up_notify_event_x801(struct msg_head *msg)
{
	int ret;
	struct sk_buff *skb = NULL;
        //struct nlmsghdr *nlh = NULL;
        //void *pdata = NULL;
        void *hdr = NULL;

	if (msg == NULL)
		return -1;

	mutex_lock(&g_send_mtx);
	if (!g_nl_ctx.native_pid) {// || (g_nl_ctx.nlfd == NULL)
		printk(KERN_ERR"%s: err pid = %d\n",
			__func__, g_nl_ctx.native_pid);
		ret = -1;
		goto nty_end;
	}

	skb = genlmsg_new(nla_total_size(msg->len), GFP_KERNEL);
	if (!skb) {
		ret = -ENOMEM;
		goto nty_end;
	}
	hdr = genlmsg_put(skb, 0, 0, &rsmc_genl_family, 0, 1);
	if (!hdr || nla_put(skb, msg->type, msg->len, msg)) {
		kfree_skb(skb);
		ret = -EMSGSIZE;
		goto nty_end;
	}
	genlmsg_end(skb, hdr);
	/* skb will be freed in netlink_unicast */
        ret = genlmsg_unicast(&init_net, skb, READ_ONCE(g_nl_ctx.native_pid));

	//ret = netlink_unicast(g_nl_ctx.nlfd, skb,
	//	g_nl_ctx.native_pid, MSG_DONTWAIT);

nty_end:
	mutex_unlock(&g_send_mtx);
	return ret;
}

int rsmc_up_msg_thread(void *data)
{
	struct msg_entity *msg = NULL;

	printk(KERN_INFO"%s: enter", __func__);

	while (!kthread_should_stop()) {
		if (down_timeout(&g_nl_ctx.up_sema, HZ / 2))
			continue;
		if (!READ_ONCE(g_nl_ctx.native_pid))
			continue;
		msg = rsmc_nl_up_get_msg();
		while (msg != NULL) {
			rsmc_nl_up_notify_event_x801(&msg->msg);
			kfree(msg);
			msg = rsmc_nl_up_get_msg();
		}
	}
	return 0;
}

int rsmc_dn_msg_thread(void *data)
{
	struct msg_entity *msg = NULL;
	printk(KERN_INFO"%s: enter", __func__);
	while (!kthread_should_stop()) {
		if (down_timeout(&g_nl_ctx.dn_inter_sema, HZ / 2))
			continue;
		if (!READ_ONCE(g_nl_ctx.native_pid))
			continue;
		msg = rsmc_nl_dn_get_inter_msg();
		while (msg != NULL) {
			rsmc_process_cmd_x801(&msg->msg);
			kfree(msg);
			msg = rsmc_nl_dn_get_inter_msg();
		}
	}
	return 0;
}

static void rsmc_stop_workers(void)
{
	if (g_nl_ctx.dn_task)
		kthread_stop(g_nl_ctx.dn_task);
	if (g_nl_ctx.up_task)
		kthread_stop(g_nl_ctx.up_task);
}

int rsmc_init_x801(void)
{
	int ret;

	sema_init(&g_nl_ctx.up_sema, 0);
	sema_init(&g_nl_ctx.dn_inter_sema, 0);
	spin_lock_init(&g_nl_ctx.up_lock);
	spin_lock_init(&g_nl_ctx.dn_inter_lock);
	spin_lock_init(&g_nl_ctx.dn_spi_lock);
	g_nl_ctx.up_task = kthread_run(rsmc_up_msg_thread, NULL, "rsmc_nl_up_thread");
	if (IS_ERR(g_nl_ctx.up_task))
		return PTR_ERR(g_nl_ctx.up_task);
	g_nl_ctx.dn_task = kthread_run(rsmc_dn_msg_thread, NULL, "rsmc_nl_dn_thread");
	if (IS_ERR(g_nl_ctx.dn_task)) {
		kthread_stop(g_nl_ctx.up_task);
		return PTR_ERR(g_nl_ctx.dn_task);
	}
	g_nl_ctx.mod_cb[RSMC_DEVICE] = module_init_map[RSMC_DEVICE].reg(rsmc_nl_up_msg_notify);
	if (!g_nl_ctx.mod_cb[RSMC_DEVICE]) {
		rsmc_stop_workers();
		return -ENODEV;
	}
	ret = genl_register_family(&rsmc_genl_family);
	if (ret) {
		rsmc_stop_workers();
		module_init_map[RSMC_DEVICE].unreg(0);
		return ret;
	}
	WRITE_ONCE(g_nl_ctx.chan_state, NETLINK_MSG_LOOP_INIT);
	return 0;
}

void rsmc_exit_x801(void)
{
	WRITE_ONCE(g_nl_ctx.chan_state, NETLINK_MSG_LOOP_EXIT);
	rsmc_stop_workers();
	genl_unregister_family(&rsmc_genl_family);
	module_init_map[RSMC_DEVICE].unreg(0);
	rsmc_stop_heartbeat_x801();
	rsmc_clear_dn_inter_msg_list();
	rsmc_clear_dn_spi_msg_list();
	rsmc_clear(g_nl_ctx.up_list, &g_nl_ctx.up_start, &g_nl_ctx.up_end,
		   &g_nl_ctx.up_lock);
}
