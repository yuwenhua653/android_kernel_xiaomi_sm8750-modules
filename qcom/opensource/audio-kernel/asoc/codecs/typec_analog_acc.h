/* SPDX-License-Identifier: GPL-2.0-only */
/* Copyright (c) 2024, Xiaomi Corporation, Inc. All rights reserved. */
#ifndef TYPEC_ANALOG_ACC_H
#define TYPEC_ANALOG_ACC_H

struct snd_soc_component;

int typec_analog_acc_init(struct snd_soc_component *component);
void typec_analog_acc_exit(struct snd_soc_component *component);

#endif
