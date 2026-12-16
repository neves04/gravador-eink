#include "ui.h"
#include "lang.h"
#include "app.h"
#include "board_power.h"
#include "buttons.h"
#include "epd.h"
#include "gfx.h"
#include "recorder.h"
#include "recq.h"
#include "storage.h"
#include "sync.h"
#include "portal.h"
#include "qrcode.h"

#include <stdio.h>
#include <string.h>
#include <time.h>
#include "esp_log.h"
#include "esp_timer.h"

#define FULL_REFRESH_EVERY 20  // partial refreshes between full ones (ghosting)
#define MESSAGE_MS         6000

static const char *TAG = "ui";
static const char *WDAY_PT[] = { "dom", "seg", "ter", "qua", "qui", "sex", "sáb" };
static const char *MON_PT[] = { "jan", "fev", "mar", "abr", "mai", "jun",
                                "jul", "ago", "set", "out", "nov", "dez" };
static const char *WDAY_EN[] = { "Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat" };
static const char *MON_EN[] = { "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec" };

static char s_msg[40];
static int64_t s_msg_until;
static int s_last_mode = -1;

void ui_flash_message(const char *msg)
{
    snprintf(s_msg, sizeof(s_msg), "%s", msg);
    s_msg_until = esp_timer_get_time() / 1000 + MESSAGE_MS;
}

static void show(bool full)
{
    static int partials;
    if (full || ++partials >= FULL_REFRESH_EVERY) { full = true; partials = 0; }
    esp_err_t err = epd_show(gfx_fb(), full);
    if (err != ESP_OK) ESP_LOGE(TAG, "epd_show: %s", esp_err_to_name(err));
}

static void fmt_duration(char *buf, size_t len, float secs)
{
    int s = (int)secs;
    if (s >= 3600) snprintf(buf, len, "%dh%02d", s / 3600, (s / 60) % 60);
    else if (s >= 60) snprintf(buf, len, "%d min", s / 60);
    else snprintf(buf, len, "%d s", s);
}

// Medium font when the text fits the screen width, else the small one.
static const font_t *fit(const char *s)
{
    return gfx_text_width(&font_medium, s) <= EPD_W - 6 ? &font_medium : &font_small;
}

static void top_bar(const char *title)
{
    char buf[24];
    gfx_text(3, 1, &font_small, title, GFX_BLACK);
    if (power_usb_host_connected()) {
        snprintf(buf, sizeof(buf), "USB");
    } else {
        int p = battery_percent(g_app.vbat_mv);
        snprintf(buf, sizeof(buf), p >= 0 ? "%d%%" : "?", p);
    }
    int w = gfx_text_width(&font_small, buf);
    gfx_text(EPD_W - 3 - w, 1, &font_small, buf, GFX_BLACK);
    // Wi-Fi: full bars online, one bar connecting, outline when off, crossed on error,
    // nothing when not configured.
    int x = EPD_W - 3 - w - 22;
    sync_state_t st = sync_state();
    if (sync_configured()) {
        for (int i = 0; i < 3; i++) {
            int bx = x + i * 5, by = 12 - i * 3, bh = 3 + i * 3;
            bool filled = st == SYNC_ONLINE || (st == SYNC_CONNECTING && i == 0);
            if (filled) gfx_fill_rect(bx, by, 3, bh, GFX_BLACK);
            else gfx_rect(bx, by, 3, bh, GFX_BLACK);
        }
        if (st == SYNC_ERROR) {
            gfx_hline(x - 1, 15, 15, GFX_BLACK);
            gfx_hline(x - 1, 16, 15, GFX_WHITE);
        }
    }
    gfx_hline(0, 18, EPD_W, GFX_BLACK);
}

static void draw_home(void)
{
    char buf[64], dur[16];
    gfx_clear(GFX_WHITE);
    top_bar(storage_has_sd() ? "SD" : "Flash");

    time_t now = time(NULL);
    struct tm lt;
    localtime_r(&now, &lt);
    if (g_app.time_valid) {
        snprintf(buf, sizeof(buf), "%02d:%02d", lt.tm_hour, lt.tm_min);
        gfx_text_aligned(20, &font_big, buf, GFX_CENTER, GFX_BLACK);
        if (g_lang == LANG_PT) snprintf(buf, sizeof(buf), "%s, %d %s", WDAY_PT[lt.tm_wday], lt.tm_mday, MON_PT[lt.tm_mon]);
        else snprintf(buf, sizeof(buf), "%s, %s %d", WDAY_EN[lt.tm_wday], MON_EN[lt.tm_mon], lt.tm_mday);
    } else {
        gfx_text_aligned(20, &font_big, "--:--", GFX_CENTER, GFX_BLACK);
        snprintf(buf, sizeof(buf), L("clock not set", "hora por acertar"));
    }
    gfx_text_aligned(72, &font_small, buf, GFX_CENTER, GFX_BLACK);

    int pend = recq_pending_count();
    if (pend == 0) snprintf(buf, sizeof(buf), L("All uploaded", "Tudo enviado"));
    else snprintf(buf, sizeof(buf), pend == 1 ? L("1 note to upload", "1 nota por enviar") : L("%d notes to upload", "%d notas por enviar"), pend);
    gfx_text_aligned(98, &font_medium, buf, GFX_CENTER, GFX_BLACK);

    fmt_duration(dur, sizeof(dur), recorder_remaining_s());
    snprintf(buf, sizeof(buf), L("Room for ~%s", "Cabem ~%s"), dur);
    gfx_text_aligned(122, &font_small, buf, GFX_CENTER, GFX_BLACK);

    gfx_hline(0, 144, EPD_W, GFX_BLACK);
    int64_t now_ms = esp_timer_get_time() / 1000;
    if (s_msg[0] && now_ms < s_msg_until) {
        gfx_fill_rect(0, 145, EPD_W, 34, GFX_BLACK);
        gfx_text_aligned(153, fit(s_msg), s_msg, GFX_CENTER, GFX_WHITE);
    } else if (sync_uploading() > 0) {
        s_msg[0] = 0;
        int n = sync_uploading();
        snprintf(buf, sizeof(buf), n == 1 ? L("Uploading 1 note...", "A enviar 1 nota...") : L("Uploading %d notes...", "A enviar %d notas..."), n);
        gfx_text_aligned(154, &font_small, buf, GFX_CENTER, GFX_BLACK);
    } else if (!sync_configured()) {
        s_msg[0] = 0;  // first use: say how to connect it
        gfx_text_aligned(154, &font_small, L("BOOT 5s: set up Wi-Fi", "BOOT 5s: ligar ao Wi-Fi"), GFX_CENTER, GFX_BLACK);
    } else if (sync_state() == SYNC_ERROR && pend > 0 && sync_last_error()) {
        s_msg[0] = 0;
        snprintf(buf, sizeof(buf), L("Not sent: %s", "Por enviar: %s"), sync_last_error());
        gfx_text_aligned(154, &font_small, buf, GFX_CENTER, GFX_BLACK);
    } else {
        s_msg[0] = 0;
        rec_meta_t last;
        if (recq_latest(&last, false)) {
            char when[32] = "";
            if (last.started > 0) {
                time_t t = last.started;
                struct tm l;
                localtime_r(&t, &l);
                snprintf(when, sizeof(when), "%d/%d %02d:%02d", l.tm_mday, l.tm_mon + 1, l.tm_hour, l.tm_min);
            }
            int s = last.dur_ms / 1000;
            snprintf(buf, sizeof(buf), L("Last: %s · %d:%02d", "Última: %s · %d:%02d"), when, s / 60, s % 60);
        } else {
            snprintf(buf, sizeof(buf), L("No notes yet", "Ainda sem notas"));
        }
        gfx_text_aligned(154, &font_small, buf, GFX_CENTER, GFX_BLACK);
    }
    gfx_text_aligned(183, &font_small, L("PWR record · BOOT menu", "PWR gravar · BOOT menu"), GFX_CENTER, GFX_BLACK);
}

static void draw_tasks(void)
{
    gfx_clear(GFX_WHITE);
    top_bar(L("Tasks", "Tarefas"));
    FILE *f = fopen(SYNC_TASKS_FILE, "r");
    if (!f) {
        gfx_text_wrap(6, 30, 188, 7, &font_small,
                      sync_configured()
                          ? L("No tasks yet.\n\nTasks from your notes show up here after a sync "
                              "(BOOT 2s).",
                              "Ainda sem tarefas.\n\nAs tarefas das tuas notas aparecem aqui depois "
                              "de sincronizar (BOOT 2s).")
                          : L("No tasks yet.\n\nSet up Wi-Fi and the server (BOOT 5s) to get the "
                              "tasks from your notes.",
                              "Ainda sem tarefas.\n\nConfigura o Wi-Fi e o servidor (BOOT 5s) para "
                              "receberes as tarefas das tuas notas."),
                      GFX_BLACK);
        gfx_text_aligned(183, &font_small, L("BOOT: next", "BOOT: seguinte"), GFX_CENTER, GFX_BLACK);
        return;
    }
    char line[420];
    int y = 28, shown = 0, total = 0;
    const int lh = font_small.line_h, bottom = 162;  // room below for "+N" and the hint
    while (fgets(line, sizeof(line), f)) {
        char *text = strtok(line, "\t\n");
        if (!text || !*text) continue;
        char *owner = strtok(NULL, "\t\n");
        total++;
        if (y + lh > bottom) continue;  // no room: only counted
        char item[440];
        snprintf(item, sizeof(item), "%s%s%s", text, owner && *owner ? " - " : "", owner && *owner ? owner : "");
        gfx_rect(4, y + 3, 9, 9, GFX_BLACK);
        int max_lines = (bottom - y) / lh;
        if (max_lines > 2) max_lines = 2;
        int used = gfx_text_wrap(18, y, 178, max_lines, &font_small, item, GFX_BLACK);
        y += used * lh + 4;
        shown++;
    }
    fclose(f);
    if (total == 0) {
        gfx_text_wrap(6, 30, 188, 4, &font_small, L("Nothing to do.", "Nada por fazer."), GFX_BLACK);
    } else if (shown < total) {
        char more[40];
        snprintf(more, sizeof(more), L("+%d on the server", "+%d no servidor"), total - shown);
        gfx_text_aligned(165, &font_small, more, GFX_RIGHT, GFX_BLACK);
    }
    gfx_text_aligned(183, &font_small, L("BOOT: next", "BOOT: seguinte"), GFX_CENTER, GFX_BLACK);
}

static void draw_help(void)
{
    const char *lines[][2] = {  // not static: picked in the current language
        { "PWR", L("record / stop", "gravar / parar") },
        { "BOOT", L("next screen", "ecrã seguinte") },
        { "BOOT 2s", L("sync now", "sincronizar") },
        { "BOOT 5s", L("set up Wi-Fi and server", "configurar Wi-Fi e servidor") },
        { "PWR 5s", L("sleep", "dormir") },
        { "PWR+BOOT 10s", L("erase settings", "apagar definições") },
    };
    gfx_clear(GFX_WHITE);
    top_bar(L("Help", "Ajuda"));
    for (int i = 0; i < 6; i++) {
        int y = 25 + i * 26;
        gfx_text(6, y, &font_medium, lines[i][0], GFX_BLACK);
        gfx_text(6, y + 15 - 1, &font_small, lines[i][1], GFX_BLACK);
    }
}

static void draw_audio(recorder_state_t st)
{
    char buf[40], dur[16];
    bool rec = st != RECORDER_PLAYING;
    gfx_clear(GFX_WHITE);
    gfx_fill_rect(0, 0, EPD_W, 34, GFX_BLACK);
    if (rec) {
        for (int dy = -7; dy <= 7; dy++)
            for (int dx = -7; dx <= 7; dx++)
                if (dx * dx + dy * dy <= 49) gfx_pixel(20 + dx, 17 + dy, GFX_WHITE);
    }
    const char *title = st == RECORDER_FINISHING ? L("SAVING", "A GUARDAR") : rec ? L("RECORDING", "A GRAVAR") : L("PLAYING", "A OUVIR");
    gfx_text(rec ? 36 : 10, 7, &font_medium, title, GFX_WHITE);
    if (rec) {
        int w = gfx_text_width(&font_small, recorder_target());
        gfx_text(EPD_W - 6 - w, 10, &font_small, recorder_target(), GFX_WHITE);
    }

    int s = (int)recorder_elapsed_s();
    if (s >= 3600) snprintf(buf, sizeof(buf), "%d:%02d:%02d", s / 3600, (s / 60) % 60, s % 60);
    else snprintf(buf, sizeof(buf), "%02d:%02d", s / 60, s % 60);
    gfx_text_aligned(50, &font_big, buf, GFX_CENTER, GFX_BLACK);
    if (rec) {
        fmt_duration(dur, sizeof(dur), recorder_remaining_s());
        snprintf(buf, sizeof(buf), L("~%s left", "cabem mais ~%s"), dur);
        gfx_text_aligned(104, &font_small, buf, GFX_CENTER, GFX_BLACK);
    }

    int lvl = recorder_level();
    gfx_rect(10, 128, 180, 18, GFX_BLACK);
    gfx_fill_rect(12, 130, 176 * lvl / 100, 14, GFX_BLACK);
    for (int x = 10; x <= 190; x += 30) gfx_vline(x, 147, 4, GFX_BLACK);

    gfx_text_aligned(176, &font_small, rec ? L("PWR to stop", "PWR para parar") : L("BOOT to stop", "BOOT para parar"), GFX_CENTER, GFX_BLACK);
}

// --- setup portal screen ----------------------------------------------------------

static uint8_t s_qr[41 * 41];  // modules of the last QR code (version <= 6)
static int s_qr_size;

static void qr_store(esp_qrcode_handle_t q)
{
    s_qr_size = esp_qrcode_get_size(q);
    if (s_qr_size > 41) s_qr_size = 0;
    for (int y = 0; y < s_qr_size; y++)
        for (int x = 0; x < s_qr_size; x++) s_qr[y * 41 + x] = esp_qrcode_get_module(q, x, y);
}

static void draw_setup(void)
{
    gfx_clear(GFX_WHITE);
    top_bar(L("Setup", "Configuração"));
    portal_state_t st = portal_state();
    if (st == PORTAL_WAITING) {
        // Scanning the code joins the recorder's network; the phone then opens the page.
        char wifi[96];
        snprintf(wifi, sizeof(wifi), "WIFI:T:WPA;S:%s;P:%s;;", portal_ssid(), portal_password());
        esp_qrcode_config_t cfg = ESP_QRCODE_CONFIG_DEFAULT();
        cfg.display_func = qr_store;
        cfg.max_qrcode_version = 6;
        s_qr_size = 0;
        esp_qrcode_generate(&cfg, wifi);
        // White margin around the code (quiet zone): scanners need it.
        int scale = s_qr_size ? 87 / s_qr_size : 0, x0 = 9, y0 = 31;
        for (int y = 0; y < s_qr_size; y++)
            for (int x = 0; x < s_qr_size; x++)
                if (s_qr[y * 41 + x]) gfx_fill_rect(x0 + x * scale, y0 + y * scale, scale, scale, GFX_BLACK);
        int tx = x0 + s_qr_size * scale + 10;
        gfx_text_wrap(tx, 36, EPD_W - tx - 2, 5, &font_small,
                      L("Scan with your phone camera", "Lê com a câmara do telemóvel"), GFX_BLACK);
        char buf[48];
        snprintf(buf, sizeof(buf), L("Network: %s", "Rede: %s"), portal_ssid());
        gfx_text(4, 124, &font_small, buf, GFX_BLACK);
        snprintf(buf, sizeof(buf), "Password: %s", portal_password());
        gfx_text(4, 141, &font_small, buf, GFX_BLACK);
        gfx_text(4, 158, &font_small, L("Page: 192.168.4.1", "Página: 192.168.4.1"), GFX_BLACK);
    } else {
        const char *head = st == PORTAL_TESTING ? L("Testing...", "A testar...") : st == PORTAL_OK ? L("All set!", "Tudo certo!") : L("It did not work", "Não funcionou");
        gfx_text_aligned(34, &font_medium, head, GFX_CENTER, GFX_BLACK);
        gfx_text_wrap(6, 62, 188, 6, &font_small, portal_message(), GFX_BLACK);
    }
    gfx_text_aligned(183, &font_small, L("BOOT 5s: exit", "BOOT 5s: sair"), GFX_CENTER, GFX_BLACK);
}

void ui_render(screen_t screen)
{
    recorder_state_t st = recorder_state();
    int mode = st != RECORDER_IDLE ? 100 + (st == RECORDER_PLAYING) : screen;
    if (st != RECORDER_IDLE) draw_audio(st);
    else if (portal_active()) { draw_setup(); mode = 50 + portal_state(); }
    else if (screen == SCREEN_TASKS) draw_tasks();
    else if (screen == SCREEN_HELP) draw_help();
    else draw_home();
    // Full refresh when entering/leaving the recording screen (clears ghosting);
    // partial is enough between menu screens.
    bool full = (mode >= 100) != (s_last_mode >= 100) || s_last_mode < 0;
    s_last_mode = mode;
    show(full);
}

void ui_sleep_screen(const char *why)
{
    gfx_clear(GFX_WHITE);
    top_bar(L("Sleeping", "A dormir"));
    const char *head = why ? why : L("Sleeping", "A dormir");
    gfx_text_aligned(70, fit(head), head, GFX_CENTER, GFX_BLACK);
    gfx_text_aligned(100, &font_small, L("PWR wakes up", "PWR acorda"), GFX_CENTER, GFX_BLACK);
    int pend = recq_pending_count();
    if (pend) {
        char buf[32];
        snprintf(buf, sizeof(buf), L("%d to upload", "%d por enviar"), pend);
        gfx_text_aligned(130, &font_small, buf, GFX_CENTER, GFX_BLACK);
    }
    show(true);
    s_last_mode = -1;
}
