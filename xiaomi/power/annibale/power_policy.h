/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ANNIBALE_POWER_POLICY_H
#define ANNIBALE_POWER_POLICY_H

#define POWER_CPUS 8
#define LIMIT_LENGTH 128

static inline bool limit_separator(char c)
{
	return c == ' ' || c == '\n' || c == '\t' || c == ',' || c == ';';
}

/* One bounded list of cpuN percentage pairs. No partial updates. */
static inline int parse_limits(const char *buf, size_t size, unsigned int *rates)
{
	unsigned int temp[POWER_CPUS], seen = 0, cpu;
	size_t i = 0;

	if (!size || size >= LIMIT_LENGTH)
		return -EINVAL;
	for (cpu = 0; cpu < POWER_CPUS; cpu++)
		temp[cpu] = 100;
	while (i < size) {
		unsigned int rate = 0;

		if (limit_separator(buf[i])) {
			i++;
			continue;
		}
		if (size - i < 6 || memcmp(buf + i, "cpu", 3))
			return -EINVAL;
		i += 3;
		cpu = (unsigned int)(buf[i++] - '0');
		if (cpu >= POWER_CPUS || (seen & (1U << cpu)))
			return -EINVAL;
		if (buf[i] != ' ' && buf[i] != '\t')
			return -EINVAL;
		while (i < size && (buf[i] == ' ' || buf[i] == '\t'))
			i++;
		if (i == size || buf[i] < '0' || buf[i] > '9')
			return -EINVAL;
		do {
			rate = rate * 10 + buf[i++] - '0';
			if (rate > 100)
				return -ERANGE;
		} while (i < size && buf[i] >= '0' && buf[i] <= '9');
		if (i < size && buf[i] == '%')
			i++;
		if (i < size && !limit_separator(buf[i]))
			return -EINVAL;
		seen |= 1U << cpu;
		temp[cpu] = rate;
	}
	if (!seen)
		return -EINVAL;
	memcpy(rates, temp, sizeof(temp));
	return 0;
}

/* Table order is descending. A shared domain takes the strongest cap. */
static inline unsigned int cap_index(unsigned int count, unsigned int rate)
{
	return !count || rate >= 100 ? 0 : (count - 1) * (100 - rate) / 100;
}
#endif
