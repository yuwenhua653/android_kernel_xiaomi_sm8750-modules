/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_MPM_POLICY_H
#define ANNIBALE_MPM_POLICY_H

/* Annibale's supported page size is 4 KiB. Thresholds are page counts. */
#define MPM_PAGES_PER_MB	256U
#define MPM_MAX_MB		32U
#define MPM_BATCH_PAGES		(4U * MPM_PAGES_PER_MB)
#define MPM_MAX_BATCHES		8U
#define MPM_TIMEOUT_MS		100U
#define MPM_MANUAL		2U

struct mpm_limits {
	unsigned int file_low, file_high;
	unsigned int anon_low, anon_high;
};

static inline bool mpm_space(char c)
{
	return c == ' ' || c == '\t' || c == '\n' || c == '\r';
}

/* Decimal only. Reject signed values, overflow, extra fields and embedded NUL. */
static inline int mpm_parse(const char *s, size_t len, unsigned int *dest,
			    unsigned int fields)
{
	size_t pos = 0;
	unsigned int i, value, digit;

	if (!len || len > 128)
		return -EINVAL;
	for (i = 0; i < fields; i++) {
		while (pos < len && mpm_space(s[pos]))
			pos++;
		if (pos == len || s[pos] < '0' || s[pos] > '9')
			return -EINVAL;
		value = 0;
		while (pos < len && !mpm_space(s[pos])) {
			if (s[pos] < '0' || s[pos] > '9')
				return -EINVAL;
			digit = s[pos++] - '0';
			if (value > (UINT_MAX - digit) / 10)
				return -ERANGE;
			value = value * 10 + digit;
		}
		dest[i] = value;
	}
	while (pos < len && mpm_space(s[pos]))
		pos++;
	return pos == len ? 0 : -EINVAL;
}

static inline bool mpm_valid(const struct mpm_limits *l, unsigned long ram)
{
	return l->file_low >= MPM_BATCH_PAGES && l->file_low < l->file_high &&
		l->anon_low >= MPM_BATCH_PAGES && l->anon_low < l->anon_high &&
		l->file_high <= ram && l->anon_high <= ram;
}

static inline int mpm_target(unsigned int request, unsigned int *target)
{
	if (request < 10 || request > MPM_MAX_MB)
		return -ERANGE;
	/* The reference uses bit 1 to force an anonymous scan. */
	if (request & 2)
		return -EOPNOTSUPP;
	*target = request * MPM_PAGES_PER_MB;
	return 0;
}

/* Never force a scan direction through a private enum. An automatic
 * request favouring anonymous pages is declined. File pressure is bounded
 * by the same lower watermark on every iteration, including forced events.
 */
static inline unsigned int mpm_batch(const struct mpm_limits *l,
				     unsigned int request, unsigned long file,
				     unsigned long anon, unsigned long remaining)
{
	unsigned long available;

	if (file <= l->file_high || (!(request & 1) && anon > l->anon_high))
		return 0;
	available = file - (anon < l->anon_low ? l->file_high : l->file_low);
	if (available > remaining)
		available = remaining;
	if (available > MPM_BATCH_PAGES)
		available = MPM_BATCH_PAGES;
	return available < 32 ? 0 : available;
}
#endif
