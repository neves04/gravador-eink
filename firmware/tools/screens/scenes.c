// Renders the recorder's screens on a PC with the real ui.c, fonts and QR code, for the
// README images (docs/images/screens.png). Built and run by render.sh; example data only.
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "app.h"
#include "lang.h"
#include "recorder.h"
#include "recq.h"
#include "sync.h"
#include "portal.h"
#include "epd.h"
#include "ui.h"

app_state_t g_app = { .vbat_mv = 3980, .time_valid = true };
volatile lang_t g_lang = LANG_EN;
static recorder_state_t rs = RECORDER_IDLE;
static int pending = 0, portal_on = 0;
static const char *outname = "x.pbm";

time_t fake_time(time_t *t) { time_t v = 1797415560; /* 2026-12-16 10:06 UTC */ if (t) *t = v; return v; }
int64_t esp_timer_get_time(void) { return 5000000; }
recorder_state_t recorder_state(void) { return rs; }
int recorder_level(void) { return 62; }
float recorder_elapsed_s(void) { return 207; }
const char *recorder_target(void) { return "SD"; }
float recorder_remaining_s(void) { return 9 * 3600 + 40 * 60; }
int recq_pending_count(void) { return pending; }
bool recq_latest(rec_meta_t *m, bool a) { memset(m, 0, sizeof(*m)); m->started = 1797413400; m->dur_ms = 754000; return true; }
bool storage_has_sd(void) { return true; }
sync_state_t sync_state(void) { return SYNC_OFF; }
bool sync_configured(void) { return true; }
const char *sync_last_error(void) { return NULL; }
int sync_uploading(void) { return 0; }
int battery_percent(int mv) { return 82; }
bool power_usb_host_connected(void) { return false; }
bool portal_active(void) { return portal_on; }
portal_state_t portal_state(void) { return PORTAL_WAITING; }
const char *portal_ssid(void) { return "gravador-a1b2c3"; }
const char *portal_password(void) { return "40718263"; }
const char *portal_message(void) { return ""; }
esp_err_t epd_show(const uint8_t *fb, bool full)
{
    FILE *f = fopen(outname, "wb");
    fprintf(f, "P4\n200 200\n");
    for (int i = 0; i < EPD_FB_SIZE; i++) fputc(~fb[i] & 0xff, f);
    fclose(f);
    return ESP_OK;
}

int main(void)
{
    setenv("TZ", "WET0WEST,M3.5.0/1,M10.5.0", 1);
    tzset();
    outname = "home.pbm"; ui_render(SCREEN_HOME);
    rs = RECORDER_RECORDING; outname = "rec.pbm"; ui_render(SCREEN_HOME); rs = RECORDER_IDLE;
    outname = "tasks.pbm"; ui_render(SCREEN_TASKS);
    portal_on = 1; outname = "setup.pbm"; ui_render(SCREEN_HOME); portal_on = 0;
    return 0;
}
