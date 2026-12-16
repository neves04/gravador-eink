// Upload loop: connect Wi-Fi only when there is something to send, upload the oldest
// note, delete it only when the server answers with the same SHA-256, repeat, then
// turn Wi-Fi off. Failures back off and never touch the recording.
#include "sync.h"
#include "lang.h"
#include "app.h"
#include "board_power.h"
#include "netcfg.h"
#include "portal.h"
#include "recorder.h"
#include "recq.h"
#include "rtc_pcf85063.h"
#include "sync_http.h"
#include "ui.h"
#include "wifi.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/time.h>
#include <time.h>
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "sync";
static const int BACKOFF_S[] = { 15, 30, 60, 120, 300, 600, 900 };
#define IDLE_CHECK_S     (15 * 60)  // periodic retry while notes are pending
#define WIFI_TIMEOUT_MS  20000
#define CLOCK_SLACK_S    5
#define TASKS_MAX        10
#define TASKS_AFTER_S    120   // summaries take a while: fetch tasks again after uploading,
#define TASKS_FOLLOWUPS  5     // ...every 2 min while the server is busy, at most 5 times
#define OTA_MIN_MV       3700  // update only with enough battery (or on USB)

static TaskHandle_t s_task;
static netcfg_t s_cfg;
static volatile sync_state_t s_state = SYNC_OFF;
static volatile const char *s_err;
static volatile int64_t s_last_ok;
static volatile int s_left;
static volatile bool s_force, s_stop, s_reload, s_hold;
static char s_ota_tried[32];  // version already attempted since boot (no retry loops)
static int s_failures;
static int s_sent_last;    // notes uploaded by the last run
static int s_server_busy;  // notes still being processed on the server at the last run
static int s_followups;    // follow-up task fetches left

sync_state_t sync_state(void) { return s_state; }
bool sync_configured(void) { return netcfg_complete(&s_cfg); }
const char *sync_last_error(void) { return (const char *)s_err; }
int64_t sync_last_ok(void) { return s_last_ok; }
int sync_uploading(void) { return s_left; }
static volatile int s_runs;
int sync_runs(void) { return s_runs; }

static void set_state(sync_state_t st, const char *err)
{
    if (s_state != st || s_err != err) g_app.redraw = true;
    s_state = st;
    s_err = err;
}

void sync_kick(bool force)
{
    if (force) s_force = true;
    if (s_task) xTaskNotifyGive(s_task);
}

void sync_stop(void)
{
    s_stop = true;
    wifi_down();
}

void sync_reload_config(void)
{
    s_reload = true;
    sync_kick(false);
}

void sync_hold(bool on)
{
    s_hold = on;
    if (!on) sync_kick(true);
}

static bool must_abort(void)
{
    return s_stop || s_hold || recorder_state() != RECORDER_IDLE;
}

// A firmware installed by OTA starts "pending verification": if it reboots before
// confirming itself, the bootloader goes back to the previous one.
void sync_confirm_firmware(const char *why)
{
    esp_ota_img_states_t st;
    const esp_partition_t *p = esp_ota_get_running_partition();
    if (esp_ota_get_state_partition(p, &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY) {
        esp_ota_mark_app_valid_cancel_rollback();
        ESP_LOGI(TAG, "firmware %s confirmed (%s)", esp_app_get_description()->version, why);
    }
}

// The server's time zone (POSIX string), so the screen shows local time anywhere.
static void apply_tz(const char *tz)
{
    if (!tz[0] || !strcmp(tz, s_cfg.tz)) return;
    if (netcfg_set("tz", tz) == ESP_OK) {
        snprintf(s_cfg.tz, sizeof(s_cfg.tz), "%s", tz);
        setenv("TZ", tz, 1);
        tzset();
        ESP_LOGI(TAG, "time zone set from server: %s", tz);
        g_app.redraw = true;
    }
}

static bool previously_rolled_back(const char *version)
{
    const esp_partition_t *bad = esp_ota_get_last_invalid_partition();
    esp_app_desc_t d;
    return bad && esp_ota_get_partition_description(bad, &d) == ESP_OK && !strcmp(d.version, version);
}

// Installs the firmware published on the server when it differs from ours. Only when
// idle, with nothing left to upload and enough battery; restarts on success.
static void maybe_update(const sync_resp_t *st)
{
    const char *mine = esp_app_get_description()->version;
    if (!st->fw_version[0] || !strcmp(st->fw_version, mine) || !strcmp(st->fw_version, s_ota_tried)) return;
    if (previously_rolled_back(st->fw_version)) {
        ESP_LOGW(TAG, "firmware %s failed before (rolled back): not installing it again", st->fw_version);
        snprintf(s_ota_tried, sizeof(s_ota_tried), "%s", st->fw_version);
        return;
    }
    int mv = battery_mv();
    if (recq_pending_count() > 0 || (mv > 0 && mv < OTA_MIN_MV && !power_usb_host_connected())) {
        ESP_LOGI(TAG, "firmware %s available; waiting (battery %d mV, %d pending)", st->fw_version, mv,
                 recq_pending_count());
        return;
    }
    snprintf(s_ota_tried, sizeof(s_ota_tried), "%s", st->fw_version);
    ESP_LOGI(TAG, "updating firmware %s -> %s (%d bytes)", mine, st->fw_version, st->fw_size);
    ui_flash_message(L("Updating...", "A atualizar..."));
    g_app.redraw = true;
    esp_err_t err = sync_ota(s_cfg.server, s_cfg.token, st->fw_sha256, st->fw_size, must_abort);
    if (err != ESP_OK) {
        if (err == ESP_ERR_INVALID_STATE) s_ota_tried[0] = 0;  // interrupted by a recording: retry later
        ui_flash_message(err == ESP_ERR_INVALID_STATE ? L("Update postponed", "Atualização adiada") : L("Update failed", "Atualização falhou"));
        return;
    }
    ESP_LOGI(TAG, "firmware %s installed, restarting", st->fw_version);
    wifi_down();
    ui_flash_message(L("Updated. Restarting...", "Atualizado. A reiniciar..."));
    vTaskDelay(pdMS_TO_TICKS(3000));
    esp_restart();
}

// The backend is on the LAN and needs no internet: its clock (from /api/v1/status)
// sets ours when the RTC was never set or has drifted.
static void sync_clock(int64_t server_time)
{
    if (server_time <= 0) return;
    int64_t now = time(NULL);
    if (g_app.time_valid && llabs(now - server_time) <= CLOCK_SLACK_S) return;
    struct timeval tv = { .tv_sec = server_time };
    settimeofday(&tv, NULL);
    time_t t = server_time;
    struct tm utc;
    gmtime_r(&t, &utc);
    if (pcf85063_write(&utc) == ESP_OK) {
        ESP_LOGI(TAG, "clock set from server (was %s by %lld s)", g_app.time_valid ? "off" : "unset",
                 (long long)(server_time - now));
        g_app.time_valid = true;
        g_app.redraw = true;
    }
}

// Fetches the open tasks and replaces the cached file (atomically).
static void fetch_tasks(void)
{
    static char buf[TASKS_MAX * 400];
    int n, http;
    esp_err_t err = sync_get_tasks(s_cfg.server, s_cfg.token, TASKS_MAX, buf, sizeof(buf), &n, &http);
    if (http == 404) {  // server without summaries (no Ollama, older version): no tasks
        if (unlink(SYNC_TASKS_FILE) == 0) g_app.redraw = true;
        return;
    }
    if (err != ESP_OK || http != 200) {
        ESP_LOGW(TAG, "could not fetch tasks (HTTP %d)", http);
        return;
    }
    FILE *f = fopen(SYNC_TASKS_FILE ".tmp", "w");
    if (!f) return;
    bool ok = fputs(buf, f) >= 0;
    ok = (fclose(f) == 0) && ok;
    if (ok) {
        unlink(SYNC_TASKS_FILE);
        ok = rename(SYNC_TASKS_FILE ".tmp", SYNC_TASKS_FILE) == 0;
    }
    if (ok) {
        ESP_LOGI(TAG, "%d open task(s)", n);
        g_app.redraw = true;
    }
}

// Uploads one note. Returns false when the run should stop (error or abort).
static bool upload_one(rec_meta_t *m)
{
    char path[64], sha[65];
    recq_wav_path(m, path, sizeof(path));
    if (sha256_file(path, sha) != ESP_OK) {
        ESP_LOGE(TAG, "%s: cannot read the audio file", m->id);
        set_state(SYNC_ERROR, L("Cannot read note", "Erro a ler nota"));
        return false;
    }
    if (m->state != REC_SENT) {
        m->state = REC_SENT;  // "sent, not confirmed": still counted as pending
        recq_save(m);
    }
    sync_resp_t r;
    int64_t t0 = esp_log_timestamp();
    esp_err_t err = sync_put_recording(s_cfg.server, s_cfg.token, m->id, path, sha, m->started,
                                       wifi_device_id(), must_abort, &r);
    if (err == ESP_ERR_INVALID_STATE) {
        ESP_LOGI(TAG, "%s: upload paused (recording has priority)", m->id);
        return false;
    }
    if (err != ESP_OK) {
        set_state(SYNC_ERROR, L("Server unreachable", "Servidor inacessível"));
        return false;
    }
    if ((r.http_status == 200 || r.http_status == 201) && !strcmp(r.sha256, sha)) {
        ESP_LOGI(TAG, "%s: confirmed (%lu bytes in %lu ms)", m->id, (unsigned long)m->bytes,
                 (unsigned long)(esp_log_timestamp() - t0));
        recq_confirm(m);
        g_app.redraw = true;
        return true;
    }
    m->attempts++;
    recq_save(m);
    ESP_LOGW(TAG, "%s: HTTP %d, server sha %.12s, local %.12s", m->id, r.http_status, r.sha256, sha);
    switch (r.http_status) {
    case 401: set_state(SYNC_ERROR, L("Invalid token", "Token inválido")); break;
    case 409: set_state(SYNC_ERROR, L("Conflict on server", "Conflito no servidor")); break;
    case 413: set_state(SYNC_ERROR, L("Note too large", "Nota grande demais")); break;
    default:  set_state(SYNC_ERROR, L("Server error", "Erro no servidor")); break;
    }
    return false;
}

// One sync run. Returns true on success (queue emptied or nothing to do).
static bool run(bool force)
{
    s_sent_last = 0;
    s_server_busy = 0;
    if (!netcfg_complete(&s_cfg)) {
        set_state(SYNC_OFF, force ? L("Wi-Fi not set up", "Wi-Fi por configurar") : NULL);
        return true;
    }
    if (s_hold) return true;  // setup portal open: it owns the Wi-Fi
    if (recq_pending_count() == 0 && !force) {
        set_state(SYNC_OFF, NULL);  // nothing to send: an old error no longer matters
        return true;
    }
    if (must_abort()) return false;

    set_state(SYNC_CONNECTING, NULL);
    esp_err_t err = wifi_up(s_cfg.ssid, s_cfg.pass, WIFI_TIMEOUT_MS);
    if (err != ESP_OK) {
        set_state(SYNC_ERROR, err == ESP_ERR_NOT_FOUND          ? L("Network not found", "Rede não encontrada")
                              : err == ESP_ERR_INVALID_RESPONSE ? L("Wrong Wi-Fi password", "Password Wi-Fi errada")
                                                                : L("No Wi-Fi", "Sem Wi-Fi"));
        return false;
    }
    set_state(SYNC_ONLINE, NULL);

    sync_resp_t st;
    sync_report_t rep = { .device_id = wifi_device_id(), .firmware = esp_app_get_description()->version,
                          .battery_mv = g_app.vbat_mv, .rssi = wifi_rssi(), .pending = recq_pending_count() };
    if (sync_get_status(s_cfg.server, s_cfg.token, &rep, &st) != ESP_OK || st.http_status == 0) {
        set_state(SYNC_ERROR, L("Server unreachable", "Servidor inacessível"));
        wifi_down();
        return false;
    }
    if (st.http_status == 401) {
        set_state(SYNC_ERROR, L("Invalid token", "Token inválido"));
        wifi_down();
        return false;
    }
    sync_clock(st.server_time);
    apply_tz(st.tz);
    if (st.lang[0]) lang_set(st.lang);  // chosen on the server's settings page
    s_server_busy = st.server_busy;
    sync_confirm_firmware("server reached");

    bool ok = true;
    int sent = 0;
    rec_meta_t m;
    while (ok && recq_oldest_pending(&m)) {
        s_left = recq_pending_count();
        g_app.redraw = true;
        ok = upload_one(&m);
        if (ok) sent++;
    }
    s_left = 0;
    if (ok) fetch_tasks();
    s_sent_last = sent;
    if (ok && !must_abort()) maybe_update(&st);
    wifi_down();
    if (ok) {
        s_last_ok = time(NULL);
        set_state(SYNC_OFF, NULL);
        if (sent) ui_flash_message(sent == 1 ? L("1 note uploaded", "1 nota enviada") : L("Notes uploaded", "Notas enviadas"));
    }
    return ok;
}

static void task(void *arg)
{
    TickType_t wait = pdMS_TO_TICKS(5000);  // first look shortly after boot
    for (;;) {
        ulTaskNotifyTake(pdTRUE, wait);
        if (s_stop) { vTaskDelay(portMAX_DELAY); }
        if (s_reload) {
            s_reload = false;
            netcfg_load(&s_cfg);
            s_failures = 0;
            set_state(SYNC_OFF, NULL);
        }
        bool force = s_force;
        s_force = false;
        if (recorder_state() != RECORDER_IDLE) {  // try again once the recording ends
            wait = pdMS_TO_TICKS(IDLE_CHECK_S * 1000);
            continue;
        }
        bool done = run(force);
        s_runs++;
        if (done) {
            s_failures = 0;
            wait = pdMS_TO_TICKS(IDLE_CHECK_S * 1000);
            if (s_sent_last > 0) s_followups = TASKS_FOLLOWUPS;
            // Come back for the tasks of the notes just sent, while the server is still
            // working on them (it may have a queue of other notes first).
            if (s_followups > 0 && (s_sent_last > 0 || s_server_busy > 0)) {
                s_followups--;
                s_force = true;
                wait = pdMS_TO_TICKS(TASKS_AFTER_S * 1000);
            }
        } else {
            int n = sizeof(BACKOFF_S) / sizeof(BACKOFF_S[0]);
            int delay = BACKOFF_S[s_failures < n ? s_failures : n - 1];
            if (s_failures < n) s_failures++;
            ESP_LOGW(TAG, "%s; next attempt in %d s", s_err ? (const char *)s_err : "paused", delay);
            wait = pdMS_TO_TICKS(delay * 1000);
        }
    }
}

void sync_start(void)
{
    netcfg_load(&s_cfg);
    ESP_LOGI(TAG, "network %s", netcfg_complete(&s_cfg) ? "configured" : "not configured");
    // No valid clock at boot (RTC flag set, e.g. after flashing over USB): ask the
    // server for the time right away instead of waiting for the next note.
    if (!g_app.time_valid) s_force = true;
    xTaskCreatePinnedToCore(task, "sync", 6144, NULL, 3, &s_task, 0);
}
