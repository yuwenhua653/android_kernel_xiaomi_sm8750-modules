/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef uint32_t u32;
typedef uint64_t u64;
enum { DSI_BACKLIGHT_DCS = 2, DRM_PANEL_EVENT_HBM_ON = 5,
	DRM_PANEL_EVENT_HBM_OFF, PANEL_EVENT_NOTIFICATION_PRIMARY = 1 };
struct dt { u64 id; u32 max; bool has_id, has_max; };
struct dsi_parser_utils {
	struct dt *data;
	int (*read_u64)(struct dt *, const char *, u64 *);
	int (*read_u32)(struct dt *, const char *, u32 *);
};
struct dsi_panel {
	struct dsi_parser_utils utils;
	struct { bool ext_bridge_mode; } host_config;
	struct { int type; u32 bl_max_level; } bl_config;
	struct { u32 normal_max; } annibale;
};
struct sde_connector {
	int *panel;
	bool *encoder;
	bool annibale_hbm_requested;
};
struct panel_event_notification {
	int notif_type;
	struct { u32 old_fps, new_fps; bool early_trigger; } notif_data;
	int *panel;
};
static int drm_panel, events[8];
static unsigned int event_count;
static bool sde_encoder_is_primary_display(const bool *encoder)
{
	return *encoder;
}
static int read_id(struct dt *dt, const char *name, u64 *value)
{
	assert(!strcmp(name, "mi,panel-id"));
	*value = dt->id;
	return dt->has_id ? 0 : -1;
}
static int read_max(struct dt *dt, const char *name, u32 *value)
{
	assert(!strcmp(name, "mi,max-brightness-normal"));
	*value = dt->max;
	return dt->has_max ? 0 : -1;
}
static void panel_event_notification_trigger(int tag, struct panel_event_notification *n)
{
	assert(tag == PANEL_EVENT_NOTIFICATION_PRIMARY && n->panel == &drm_panel);
	assert(n->notif_data.early_trigger && !n->notif_data.old_fps && !n->notif_data.new_fps);
	assert(event_count < sizeof(events) / sizeof(events[0]));
	events[event_count++] = n->notif_type;
}
#include "display_hbm_under_test.inc"

int main(void)
{
	const u64 ids[] = {0x005031315042020bULL, 0x0050313150420d0aULL};
	struct dt dt = {ids[0], 6750, true, true};
	struct dsi_panel p = {.utils = {&dt, read_id, read_max},
		.bl_config = {DSI_BACKLIGHT_DCS, 16383}};
	bool primary = true;
	struct sde_connector conn = {&drm_panel, &primary, false};
	unsigned int i;

	for (i = 0; i < sizeof(ids) / sizeof(ids[0]); i++) {
		dt.id = ids[i];
		dsi_panel_parse_annibale_hbm(&p);
		assert(p.annibale.normal_max == 6750);
	}
	for (i = 0; i < 8; i++) {
		dt = (struct dt){ids[1], 6750, true, true};
		p.host_config.ext_bridge_mode = false;
		p.bl_config.type = DSI_BACKLIGHT_DCS;
		switch (i) {
		case 0: dt.has_max = false; break; /* P10 omits the threshold. */
		case 1: dt.has_id = false; break;
		case 2: dt.id++; break;
		case 3: dt.max = 0; break;
		case 4: dt.max = 16383; break;
		case 5: dt.max = 16384; break;
		case 6: p.host_config.ext_bridge_mode = true; break;
		case 7: p.bl_config.type = 0; break;
		}
		dsi_panel_parse_annibale_hbm(&p);
		assert(!p.annibale.normal_max);
		sde_connector_notify_annibale_hbm(&conn, &p, 16383);
	}
	assert(event_count == 0);
	p.bl_config.type = DSI_BACKLIGHT_DCS;
	dsi_panel_parse_annibale_hbm(&p);
	conn.encoder = NULL;
	sde_connector_notify_annibale_hbm(&conn, &p, 16383);
	conn.encoder = &primary;
	primary = false;
	sde_connector_notify_annibale_hbm(&conn, &p, 16383);
	primary = true;
	conn.panel = NULL;
	sde_connector_notify_annibale_hbm(&conn, &p, 16383);
	assert(event_count == 0 && !conn.annibale_hbm_requested);
	conn.panel = &drm_panel;
	sde_connector_notify_annibale_hbm(&conn, &p, 6750);
	sde_connector_notify_annibale_hbm(&conn, &p, 6751);
	sde_connector_notify_annibale_hbm(&conn, &p, 16383);
	sde_connector_notify_annibale_hbm(&conn, &p, 6750);
	sde_connector_notify_annibale_hbm(&conn, &p, 0);
	assert(event_count == 2 && events[0] == DRM_PANEL_EVENT_HBM_ON);
	assert(events[1] == DRM_PANEL_EVENT_HBM_OFF);
	return 0;
}
