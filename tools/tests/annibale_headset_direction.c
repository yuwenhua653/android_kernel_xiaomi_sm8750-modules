/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>

#define IS_ENABLED(option) (option)
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, next) ((value) = (next))
#define FSA_MIC_GND_SWAP 1
#define WCD_USBSS_GND_MIC_SWAP_HSJ 2
#define WCD_USBSS_GND_MIC_SWAP_AATC 3
#define WCD_USBSS_CABLE_CONNECT 4

struct msm_asoc_mach_data { void *fsa_handle, *wcd_usbss_handle; };
struct snd_soc_card { struct msm_asoc_mach_data *data; };
struct snd_soc_component { struct snd_soc_card *card; };
struct snd_kcontrol { int unused; };
struct snd_ctl_elem_value { struct { struct { long value[1]; } integer; } value; };
static struct { bool flip_switch, usbss_hsj_connect_enable, enable_usbc_analog; } wcd_mbhc_cfg;
static int switch_result, event;
#define snd_soc_card_get_drvdata(card) ((card)->data)

static int fsa4480_switch_event(void *handle, int what)
{
	assert(handle);
	event = what;
	return switch_result;
}

#if CONFIG_QCOM_WCD_USBSS_I2C
static int wcd_usbss_switch_update(int what, int action)
{
	assert(action == WCD_USBSS_CABLE_CONNECT);
	event = what;
	return switch_result;
}
#endif

#include "headset_methods.inc"

static void check_swap(struct snd_soc_component *component, int expected_event, bool ok)
{
	struct snd_ctl_elem_value value = {0};

	event = 0;
	wcd_mbhc_cfg.flip_switch = false;
	assert(msm_usbc_swap_gnd_mic(component, true) == ok);
	assert(event == expected_event);
	assert(!sun_headset_direction_get(NULL, &value));
	assert(value.value.integer.value[0] == ok);
}

int main(void)
{
	struct msm_asoc_mach_data data = {0};
	struct snd_soc_card card = {.data = &data};
	struct snd_soc_component component = {.card = &card};

	check_swap(&component, 0, false);
	data.fsa_handle = &data;
	check_swap(&component, CONFIG_QCOM_FSA4480_I2C ? FSA_MIC_GND_SWAP : 0,
		   CONFIG_QCOM_FSA4480_I2C);
	switch_result = -5;
	check_swap(&component, CONFIG_QCOM_FSA4480_I2C ? FSA_MIC_GND_SWAP : 0, false);
	data.fsa_handle = NULL;
	data.wcd_usbss_handle = &data;
	switch_result = 0;
	check_swap(&component, 0, false);
	wcd_mbhc_cfg.enable_usbc_analog = true;
	check_swap(&component, CONFIG_QCOM_WCD_USBSS_I2C ? WCD_USBSS_GND_MIC_SWAP_AATC : 0,
		   CONFIG_QCOM_WCD_USBSS_I2C);
	wcd_mbhc_cfg.usbss_hsj_connect_enable = true;
	check_swap(&component, CONFIG_QCOM_WCD_USBSS_I2C ? WCD_USBSS_GND_MIC_SWAP_HSJ : 0,
		   CONFIG_QCOM_WCD_USBSS_I2C);
	switch_result = -5;
	check_swap(&component, CONFIG_QCOM_WCD_USBSS_I2C ? WCD_USBSS_GND_MIC_SWAP_HSJ : 0, false);
	return 0;
}
