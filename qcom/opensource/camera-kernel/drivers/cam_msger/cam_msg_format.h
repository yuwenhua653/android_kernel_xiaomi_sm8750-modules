/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef CAM_MSG_FORMAT_H
#define CAM_MSG_FORMAT_H

/* The receiving HAL expects the sender and the payload together, separated by '|'. */
static inline int cam_msg_parse(const char *buff, size_t length, struct m_item *item)
{
	const char *to, *from, *payload;
	size_t to_len, from_len, data_len;

	if (length < 8 || length >= sizeof(item->data) || memcmp(buff, "snd|", 4))
		return WRITE_ERROR_FORMAT_INVALID;
	to = buff + 4;
	from = memchr(to, '|', length - 4);
	if (!from)
		return WRITE_ERROR_FORMAT_INVALID;
	to_len = from++ - to;
	data_len = length - (from - buff);
	payload = memchr(from, '|', data_len);
	if (!payload)
		return WRITE_ERROR_FORMAT_INVALID;
	from_len = payload - from;
	if (!to_len || to_len >= sizeof(item->to) ||
	    !from_len || from_len >= sizeof(item->from))
		return WRITE_ERROR_FORMAT_INVALID;
	memcpy(item->to, to, to_len);
	item->to[to_len] = '\0';
	memcpy(item->from, from, from_len);
	item->from[from_len] = '\0';
	memcpy(item->data, from, data_len);
	item->data[data_len] = '\0';
	return 0;
}
#endif
