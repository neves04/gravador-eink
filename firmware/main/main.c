// E-ink voice note recorder. Phase 3: persistent recording (microSD or flash) with a queue.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "driver/rtc_io.h"
#include "lang.h"
#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_log.h"
#include "esp_psram.h"
#include "esp_sleep.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"

#include "app.h"
#include "esp_timer.h"
#include "board_i2c.h"
#include "board_pins.h"
#include "board_power.h"
#include "buttons.h"
#include "epd.h"
#include "netcfg.h"
#include "portal.h"
#include "recorder.h"
#include "sync.h"
#include "recq.h"
#include "rtc_pcf85063.h"
#include "shtc3.h"
#include "storage.h"
#include "ui.h"

#define SENSOR_PERIOD_S  30
// Power management (see README, "Battery")
#define AUTO_SLEEP_S     (10 * 60)  // idle time before deep sleep (not while on a PC's USB)
#define RETRY_WAKE_S     (30 * 60)  // with notes still to send: wake up and try again
#define QUIET_MAX_S      120        // a timer wake-up gives the upload this long
#define BATT_STOP_MV     3350       // a recording is closed below this (under load)
#define BATT_START_MV    3450       // no new recording below this
#define BATT_REC_CHECK_S 10
#define SD_POLL_PERIOD_S 20

static const char *TAG = "app";
app_state_t g_app;

void app_i2c_scan(void)
{
    g_app.i2c_count = board_i2c_scan(g_app.i2c_found, sizeof(g_app.i2c_found));
    char line[80] = "";
    for (int i = 0; i < g_app.i2c_count; i++) {
        snprintf(line + strlen(line), sizeof(line) - strlen(line), " 0x%02X", g_app.i2c_found[i]);
    }
    ESP_LOGI(TAG, "I2C (%d):%s", g_app.i2c_count, g_app.i2c_count ? line : " none");
}

void app_read_sensors(void)
{
    g_app.shtc3_ok = shtc3_read(&g_app.temp_c, &g_app.rh) == ESP_OK;
    g_app.vbat_mv = battery_mv();
    ESP_LOGD(TAG, "SHTC3 %s %.1f°C %.0f%% | VBAT %d mV", g_app.shtc3_ok ? "ok" : "ERROR",
             g_app.temp_c, g_app.rh, g_app.vbat_mv);
}

// wake_in_s > 0 also wakes up after that time (to retry uploads); redraw=false keeps
// the sleep screen already shown (quiet timer wake-ups do not touch the display).
static void go_to_sleep(int wake_in_s, bool redraw, const char *why)
{
    portal_stop();
    sync_stop();
    if (redraw) ui_sleep_screen(why);
    epd_sleep();
    // The codec rail stays on (and held) in deep sleep: see power_init().

    while (buttons_pressed(BTN_ID_PWR) || buttons_pressed(BTN_ID_BOOT)) vTaskDelay(pdMS_TO_TICKS(20));
    vTaskDelay(pdMS_TO_TICKS(100));

    // Keep the battery latch and the codec rail on, and the panel rail off.
    gpio_hold_en(PIN_VBAT_LATCH);
    gpio_hold_en(PIN_EPD_PWR);
    gpio_hold_en(PIN_AUDIO_PWR);
#if !SOC_GPIO_SUPPORT_HOLD_SINGLE_IO_IN_DSLP
    gpio_deep_sleep_hold_en();
#endif
    rtc_gpio_pullup_en(PIN_BTN_PWR);
    rtc_gpio_pullup_en(PIN_BTN_BOOT);
    ESP_ERROR_CHECK(esp_sleep_enable_ext1_wakeup_io((1ULL << PIN_BTN_PWR) | (1ULL << PIN_BTN_BOOT),
                                                    ESP_EXT1_WAKEUP_ANY_LOW));
    if (wake_in_s > 0) esp_sleep_enable_timer_wakeup((uint64_t)wake_in_s * 1000000ULL);
    ESP_LOGI(TAG, "deep sleep%s%s", wake_in_s > 0 ? " (timer wake-up to retry uploads)" : "",
             why ? why : "");
    esp_deep_sleep_start();
}

static void log_banner(void)
{
    const esp_app_desc_t *d = esp_app_get_description();
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    uint32_t flash = 0, phys = 0;
    esp_flash_get_size(NULL, &flash);
    esp_flash_get_physical_size(NULL, &phys);
    g_app.flash_mb = phys >> 20;
    g_app.psram_mb = esp_psram_get_size() >> 20;
    ESP_LOGI(TAG, "%s %s (IDF %s) | ESP32-S3 rev %d.%d | flash %lu MB, PSRAM %lu MB",
             d->project_name, d->version, d->idf_ver, chip.revision / 100, chip.revision % 100,
             (unsigned long)g_app.flash_mb, (unsigned long)g_app.psram_mb);
    if (phys != flash) {
        ESP_LOGW(TAG, "physical flash %lu MB != configured %lu MB", (unsigned long)(phys >> 20),
                 (unsigned long)(flash >> 20));
    }
    if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT1) {
        uint64_t pins = esp_sleep_get_ext1_wakeup_status();
        ESP_LOGI(TAG, "woken by button (%s)", (pins & (1ULL << PIN_BTN_PWR)) ? "PWR" : "BOOT");
    }
}

void app_sleep(int wake_in_s)
{
    go_to_sleep(wake_in_s, true, NULL);
}

// Looks for a microSD in the background (a mount attempt without a card takes ~1 s).
static void sd_poll_task(void *arg)
{
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(SD_POLL_PERIOD_S * 1000));
        if (recorder_state() != RECORDER_IDLE) continue;  // never touch the card in the middle of a recording
        bool had = storage_has_sd();
        if (storage_poll_sd()) {
            if (!had) recq_init();  // recover/count what is already on the card
            ui_flash_message(storage_has_sd() ? L("microSD found", "microSD detetado") : L("microSD removed", "microSD removido"));
            g_app.redraw = true;
        }
    }
}

void app_main(void)
{
    power_init();
    int64_t rail_on_us = esp_timer_get_time();
    setenv("TZ", APP_TZ, 1);
    tzset();
    log_banner();

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    lang_init();
    netcfg_t nc;  // time zone received from the server at an earlier sync
    if (netcfg_load(&nc) == ESP_OK && nc.tz[0]) {
        setenv("TZ", nc.tz, 1);
        tzset();
    }

    // Give the codec rail time to settle before touching I2C (see power_init()).
    int64_t wait_ms = 30 - (esp_timer_get_time() - rail_on_us) / 1000;
    if (wait_ms > 0) vTaskDelay(pdMS_TO_TICKS(wait_ms));
    ESP_ERROR_CHECK(board_i2c_init());
    app_i2c_scan();
    g_app.rtc_ok = pcf85063_init() == ESP_OK;
    g_app.time_valid = g_app.rtc_ok && pcf85063_to_system();
    if (shtc3_init(NULL) != ESP_OK) ESP_LOGW(TAG, "SHTC3 not responding");
    battery_init();
    app_read_sensors();

    // Recording first: storage, queue and audio before the display.
    storage_init();
    recq_init();
    if (recorder_init() != ESP_OK) ESP_LOGE(TAG, "audio init failed");

    QueueHandle_t q = buttons_init();
    if (epd_init() != ESP_OK) ESP_LOGE(TAG, "display init failed");
    bool on_usb = power_usb_host_connected();
    if (g_app.vbat_mv > 0 && g_app.vbat_mv < BATT_STOP_MV && !on_usb) {
        ESP_LOGW(TAG, "battery too low (%d mV)", g_app.vbat_mv);
        go_to_sleep(0, true, L("Battery low: charge", "Bateria fraca: carrega"));
    }
    // Woken by the timer only to retry uploads: no screen refresh, back to sleep soon.
    // (On a PC's USB there is no battery to save: wake up properly.)
    bool quiet = esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_TIMER && !on_usb;
    int pend_at_wake = recq_pending_count();
    screen_t screen = SCREEN_HOME;
    if (!quiet) ui_render(screen);
    console_start();
    sync_start();
    if (quiet) {
        ESP_LOGI(TAG, "timer wake-up: trying to upload %d note(s)", pend_at_wake);
        sync_kick(true);
    }
    int runs_at_start = sync_runs();
    int64_t last_activity = esp_timer_get_time();
    bool low_batt = false;
    int batt_s = 0;
    xTaskCreatePinnedToCore(sd_poll_task, "sd_poll", 4096, NULL, 2, NULL, 0);

    int last_min = -1, sensor_s = 0;
    recorder_state_t shown = RECORDER_IDLE;
    for (;;) {
        btn_event_t e;
        bool dirty = false;
        if (xQueueReceive(q, &e, pdMS_TO_TICKS(1000))) {
            ESP_LOGI(TAG, "button: %s", buttons_describe(&e));
            dirty = true;
            quiet = false;  // someone is using it
            last_activity = esp_timer_get_time();
            recorder_state_t rs = recorder_state();
            if (portal_active() && e.id == BTN_ID_PWR && e.kind == BTN_SHORT && rs == RECORDER_IDLE) {
                portal_stop();  // recording always comes first: leave setup and record
            }
            if (e.id == BTN_ID_PWR && e.kind == BTN_SHORT) {
                if (rs == RECORDER_RECORDING) {
                    recorder_stop();
                } else if (rs == RECORDER_IDLE && g_app.vbat_mv > 0 && g_app.vbat_mv < BATT_START_MV &&
                           !power_usb_host_connected()) {
                    screen = SCREEN_HOME;
                    ui_flash_message(L("Battery low", "Bateria fraca"));
                } else if (rs == RECORDER_IDLE) {
                    screen = SCREEN_HOME;
                    if (recorder_start() != ESP_OK) ESP_LOGE(TAG, "could not start recording");
                }
            } else if (e.id == BTN_ID_BOOT && e.kind == BTN_SHORT) {
                if (rs == RECORDER_PLAYING) recorder_stop();
                else if (rs == RECORDER_IDLE) screen = (screen + 1) % SCREEN_COUNT;
            } else if (e.id == BTN_ID_BOOT && e.kind == BTN_VERY_LONG && rs == RECORDER_IDLE) {
                screen = SCREEN_HOME;
                if (portal_active()) portal_stop();
                else portal_start();
            } else if (e.id == BTN_ID_BOOT && e.kind == BTN_LONG && rs == RECORDER_IDLE) {
                // Still held: releasing now syncs, holding on to 5 s opens the setup page.
                if (!portal_active()) screen = SCREEN_HOME;  // where the message shows
                ui_flash_message(portal_active() ? L("Hold: exit", "Mantém: sair") : L("Hold: setup", "Mantém: configurar"));
            } else if (e.id == BTN_ID_BOOT && e.kind == BTN_LONG_UP && rs == RECORDER_IDLE && !portal_active()) {
                screen = SCREEN_HOME;
                ui_flash_message(sync_configured() ? L("Syncing...", "A sincronizar...") : L("Wi-Fi not set up", "Wi-Fi por configurar"));
                sync_kick(true);
            } else if (e.id == BTN_ID_PWR && e.kind == BTN_VERY_LONG && rs == RECORDER_IDLE) {
                go_to_sleep(recq_pending_count() ? RETRY_WAKE_S : 0, true, NULL);
            } else if (e.id == BTN_ID_BOTH && e.kind == BTN_VERY_LONG && rs == RECORDER_IDLE) {
                // Forget the network settings (not the recordings: notes not yet sent stay
                // and go out once the recorder is configured again) and open the setup.
                screen = SCREEN_HOME;
                static const char *keys[] = { "ssid", "pass", "server", "token", "tz" };
                for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); i++) netcfg_set(keys[i], "");
                unlink(SYNC_TASKS_FILE);
                sync_reload_config();
                ESP_LOGW(TAG, "settings reset by the user");
                ui_flash_message(L("Settings erased", "Definições apagadas"));
                portal_start();
            }
        }
        const char *rec_err = recorder_take_error();
        if (rec_err) {
            ESP_LOGW(TAG, "recorder: %s", rec_err);
            ui_flash_message(rec_err);
            dirty = true;
        }
        recorder_state_t rs = recorder_state();
        if (rs != RECORDER_IDLE) {  // recording/playing: time and level every second
            last_activity = esp_timer_get_time();
            if (rs == RECORDER_RECORDING && ++batt_s >= BATT_REC_CHECK_S) {
                batt_s = 0;
                g_app.vbat_mv = battery_mv();
                if (g_app.vbat_mv > 0 && g_app.vbat_mv < BATT_STOP_MV && !power_usb_host_connected()) {
                    // Close the file properly now rather than lose the end to a brown-out.
                    ESP_LOGW(TAG, "battery low (%d mV): stopping the recording", g_app.vbat_mv);
                    recorder_stop();
                    low_batt = true;
                }
            }
            ui_render(screen);
            shown = rs;
            continue;
        }
        if (low_batt) {
            ui_flash_message(L("Battery low", "Bateria fraca"));
            vTaskDelay(pdMS_TO_TICKS(1500));
            go_to_sleep(0, true, L("Battery low: charge", "Bateria fraca: carrega"));
        }
        if (shown != RECORDER_IDLE) {  // a recording/playback just ended
            if (shown == RECORDER_RECORDING || shown == RECORDER_FINISHING) sync_kick(false);
            shown = RECORDER_IDLE;
            dirty = true;
        }
        int64_t t_us = esp_timer_get_time();
        if (portal_active() || sync_state() == SYNC_CONNECTING || sync_state() == SYNC_ONLINE) {
            last_activity = t_us;
        }
        if (quiet && (sync_runs() > runs_at_start || t_us > QUIET_MAX_S * 1000000LL) &&
            sync_state() != SYNC_CONNECTING && sync_state() != SYNC_ONLINE) {
            int pend = recq_pending_count();
            go_to_sleep(pend ? RETRY_WAKE_S : 0, pend != pend_at_wake, NULL);
        }
        if (!quiet && t_us - last_activity > AUTO_SLEEP_S * 1000000LL && !power_usb_host_connected()) {
            ESP_LOGI(TAG, "idle for %d min", AUTO_SLEEP_S / 60);
            go_to_sleep(recq_pending_count() ? RETRY_WAKE_S : 0, true, NULL);
        }
        if (t_us > 30LL * 60 * 1000000) {  // 30 min without a crash
            static bool confirmed;
            if (!confirmed) { sync_confirm_firmware("30 min uptime"); confirmed = true; }
        }
        if (++sensor_s >= SENSOR_PERIOD_S) {
            sensor_s = 0;
            app_read_sensors();
        }
        time_t now = time(NULL);
        struct tm lt;
        localtime_r(&now, &lt);
        if (lt.tm_min != last_min) { last_min = lt.tm_min; dirty = true; }
        if (g_app.redraw) { g_app.redraw = false; dirty = true; }
        if (dirty && !quiet) ui_render(screen);
    }
}
