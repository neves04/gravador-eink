// Serial console (USB-Serial-JTAG) for diagnostics. Never prints secrets.
#include <stdio.h>
#include <string.h>
#include <sys/time.h>
#include <time.h>

#include "esp_console.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_system.h"

#include "app.h"
#include "audio.h"
#include "recorder.h"
#include "recq.h"
#include "storage.h"
#include "sync.h"
#include "portal.h"
#include "lang.h"
#include "netcfg.h"
#include "wifi.h"

#include <stdlib.h>
#include "driver/usb_serial_jtag.h"
#include "esp_rom_crc.h"
#include "mbedtls/base64.h"
#include "rtc_pcf85063.h"

static const char *TAG = "console";

static int cmd_time(int argc, char **argv)
{
    if (argc == 3) {
        struct tm lt = { .tm_isdst = -1 };
        if (sscanf(argv[1], "%d-%d-%d", &lt.tm_year, &lt.tm_mon, &lt.tm_mday) != 3 ||
            sscanf(argv[2], "%d:%d:%d", &lt.tm_hour, &lt.tm_min, &lt.tm_sec) != 3) {
            printf("format: time YYYY-MM-DD HH:MM:SS (local time)\n");
            return 1;
        }
        lt.tm_year -= 1900;
        lt.tm_mon -= 1;
        time_t t = mktime(&lt);  // interpreted as local time (Lisbon TZ)
        struct tm utc;
        gmtime_r(&t, &utc);
        if (pcf85063_write(&utc) != ESP_OK) {
            printf("RTC write failed\n");
            return 1;
        }
        struct timeval tv = { .tv_sec = t };
        settimeofday(&tv, NULL);
        g_app.time_valid = true;
        g_app.redraw = true;
    } else if (argc != 1) {
        printf("usage: time [YYYY-MM-DD HH:MM:SS]\n");
        return 1;
    }
    struct tm r;
    bool valid;
    if (pcf85063_read(&r, &valid) == ESP_OK) {
        printf("RTC (UTC): %04d-%02d-%02d %02d:%02d:%02d %s\n", r.tm_year + 1900, r.tm_mon + 1,
               r.tm_mday, r.tm_hour, r.tm_min, r.tm_sec, valid ? "" : "(INVALID)");
    } else {
        printf("RTC not responding\n");
    }
    printf("At boot: %s\n", pcf85063_boot_status());
    time_t now = time(NULL);
    char buf[40];
    strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S %Z", localtime(&now));
    printf("System (local): %s\n", buf);
    return 0;
}

static int cmd_i2c(int argc, char **argv)
{
    app_i2c_scan();
    for (int i = 0; i < g_app.i2c_count; i++) printf("0x%02X ", g_app.i2c_found[i]);
    printf("\n");
    g_app.redraw = true;
    return 0;
}

static int cmd_sensors(int argc, char **argv)
{
    app_read_sensors();
    printf("T=%.2f °C  RH=%.1f %%  VBAT=%d mV\n", g_app.temp_c, g_app.rh, g_app.vbat_mv);
    g_app.redraw = true;
    return 0;
}

static int cmd_gain(int argc, char **argv)
{
    if (argc == 2) audio_set_mic_gain(strtof(argv[1], NULL));
    printf("mic gain: %.1f dB\n", audio_mic_gain());
    g_app.redraw = true;
    return 0;
}

static int cmd_volume(int argc, char **argv)
{
    if (argc == 2) audio_set_volume(atoi(argv[1]));
    printf("volume: %d\n", audio_volume());
    g_app.redraw = true;
    return 0;
}

// Sends the latest recording (WAV file) as base64 between markers. Used by
// tools/wav_dump.py. Logging is muted during the transfer.
static bool write_all(const void *data, size_t len)
{
    const uint8_t *p = data;
    while (len) {
        int w = usb_serial_jtag_write_bytes(p, len, pdMS_TO_TICKS(3000));
        if (w <= 0) return false;  // host stopped reading: give up
        p += w;
        len -= w;
    }
    return true;
}

static int cmd_wav(int argc, char **argv)
{
    rec_meta_t m;
    if (recorder_state() == RECORDER_RECORDING || !recq_latest(&m, true)) {
        printf("=====WAV-NONE===== (no recording, or still recording)\n");
        return 1;
    }
    char path[64];
    recq_wav_path(&m, path, sizeof(path));
    FILE *f = fopen(path, "rb");
    if (!f) {
        printf("cannot open %s\n", path);
        return 1;
    }
    static uint8_t buf[57 * 64];
    uint32_t crc = 0, total = 0;
    size_t n;
    while ((n = fread(buf, 1, sizeof(buf), f)) > 0) {
        crc = esp_rom_crc32_le(crc, buf, n);
        total += n;
    }
    rewind(f);

    // Normal console output drops data after 50 ms if the host is not reading (so
    // logging can never stall the recorder). A dump must not lose bytes, so it
    // writes straight to the driver and waits for the host instead.
    esp_log_level_set("*", ESP_LOG_NONE);
    fflush(stdout);
    char line[96];
    int n0 = snprintf(line, sizeof(line), "\n=====WAV-BEGIN %lu %08lx=====\n", (unsigned long)total, (unsigned long)crc);
    bool ok = write_all(line, n0);
    while (ok && (n = fread(buf, 1, sizeof(buf), f)) > 0) {
        for (size_t off = 0; ok && off < n; off += 57) {  // 57 bytes -> 76 characters
            size_t k = n - off > 57 ? 57 : n - off, olen;
            mbedtls_base64_encode((unsigned char *)line, sizeof(line) - 1, &olen, buf + off, k);
            line[olen++] = '\n';
            ok = write_all(line, olen);
        }
    }
    fclose(f);
    if (ok) ok = write_all("=====WAV-END=====\n", 18);
    esp_log_level_set("*", ESP_LOG_INFO);
    if (!ok) ESP_LOGW(TAG, "wav dump aborted: host stopped reading");
    return ok ? 0 : 1;
}

static int cmd_rec(int argc, char **argv)
{
    esp_err_t err = recorder_start();
    if (err != ESP_OK) {
        const char *e = recorder_take_error();
        printf("cannot record: %s\n", e ? e : esp_err_to_name(err));
        return 1;
    }
    g_app.redraw = true;
    if (argc == 2) {  // rec N: stops by itself after N seconds
        int secs = atoi(argv[1]);
        printf("recording %d s...\n", secs);
        vTaskDelay(pdMS_TO_TICKS(secs * 1000));
        recorder_stop();
        printf("done\n");
    } else {
        printf("recording; 'stop' or PWR to finish\n");
    }
    return 0;
}

static int cmd_stop(int argc, char **argv)
{
    recorder_stop();
    return 0;
}

static int cmd_play(int argc, char **argv)
{
    if (recorder_play_latest() != ESP_OK) {
        printf("nothing to play\n");
        return 1;
    }
    return 0;
}

static bool list_cb(const rec_meta_t *m, void *arg)
{
    printf("%-24s %-10s %6.1f s  %s\n", m->id, recq_state_name(m->state), m->dur_ms / 1000.0, m->dir);
    (*(int *)arg)++;
    return true;
}

static int cmd_list(int argc, char **argv)
{
    int n = 0;
    recq_foreach(list_cb, &n);
    printf("%d recording(s), %d not uploaded | target: %s, ~%.0f s left\n", n, recq_pending_count(),
           storage_active_root(), recorder_remaining_s());
    return 0;
}

static int set_net(const char *key, const char *value, const char *label, bool secret)
{
    esp_err_t err = netcfg_set(key, value);
    if (err != ESP_OK) {
        printf("cannot save %s: %s\n", label, esp_err_to_name(err));
        return 1;
    }
    if (secret || !value[0]) printf("%s %s\n", label, value[0] ? "saved" : "cleared");
    else printf("%s = %s\n", label, value);
    return 0;
}

static int cmd_wifi(int argc, char **argv)
{
    if (argc < 2 || argc > 3) {
        printf("usage: wifi <ssid> [password]   (quote names with spaces: wifi \"My Net\" pass)\n");
        return 1;
    }
    // Both values are saved before the sync task re-reads them, so it never tries the
    // new network with the old (or no) password.
    int rc = set_net("ssid", argv[1], "Wi-Fi network", false) ||
             set_net("pass", argc == 3 ? argv[2] : "", "Wi-Fi password", true);
    sync_reload_config();
    return rc;
}

static int cmd_server(int argc, char **argv)
{
    if (argc != 2 || (strncmp(argv[1], "http://", 7) && strncmp(argv[1], "https://", 8))) {
        printf("usage: server http://<host>:<port>\n");
        return 1;
    }
    int rc = set_net("server", argv[1], "server", false);
    sync_reload_config();
    return rc;
}

static int cmd_token(int argc, char **argv)
{
    if (argc != 2) {
        printf("usage: token <DEVICE_TOKEN from the backend .env>\n");
        return 1;
    }
    int rc = set_net("token", argv[1], "token", true);
    sync_reload_config();
    return rc;
}

static int cmd_net(int argc, char **argv)
{
    static const char *states[] = { "off", "connecting", "online", "error" };
    netcfg_t c;
    netcfg_load(&c);
    printf("device id: %s\n", wifi_device_id());
    printf("Wi-Fi:     %s (password %s)\n", c.ssid[0] ? c.ssid : "(not set)", c.pass[0] ? "set" : "not set");
    printf("server:    %s\n", c.server[0] ? c.server : "(not set)");
    printf("token:     %s\n", c.token[0] ? "set" : "not set");
    const char *err = sync_last_error();
    printf("state:     %s%s%s\n", states[sync_state()], err ? " - " : "", err ? err : "");
    if (wifi_is_up()) printf("RSSI:      %d dBm\n", wifi_rssi());
    int64_t ok = sync_last_ok();
    if (ok) {
        char buf[32];
        time_t t = ok;
        strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S", localtime(&t));
        printf("last sync: %s\n", buf);
    }
    printf("pending:   %d\n", recq_pending_count());
    return 0;
}

static int cmd_lang(int argc, char **argv)
{
    if (argc > 1 && !lang_set(argv[1]) && strcmp(argv[1], lang_code())) {
        printf("usage: lang [en|pt]\n");
        return 1;
    }
    printf("language: %s\n", lang_code());
    return 0;
}

static int cmd_sleep(int argc, char **argv)
{
    if (recorder_state() != RECORDER_IDLE) {
        printf("busy: stop first\n");
        return 1;
    }
    int s = argc > 1 ? atoi(argv[1]) : 0;
    printf("deep sleep%s (the console disconnects)\n", s > 0 ? ", timer wake-up" : "");
    fflush(stdout);
    vTaskDelay(pdMS_TO_TICKS(200));
    app_sleep(s);
    return 0;
}

static int cmd_portal(int argc, char **argv)
{
    if (portal_active()) {
        portal_stop();
        printf("setup portal closed\n");
    } else {
        portal_start();
        printf("setup portal on network %s, password %s, page http://192.168.4.1\n",
               portal_ssid(), portal_password());
    }
    g_app.redraw = true;
    return 0;
}

static int cmd_sync(int argc, char **argv)
{
    sync_kick(true);
    printf("sync requested; watch the log or run 'net'\n");
    return 0;
}

typedef struct {
    const char *id;
    rec_meta_t list[32];
    int n;
} del_ctx_t;

static bool del_cb(const rec_meta_t *m, void *arg)
{
    del_ctx_t *c = arg;
    if ((!c->id || !strcmp(c->id, m->id)) && c->n < 32) c->list[c->n++] = *m;
    return true;
}

// Development helper: deletes recordings that were never uploaded. Requires the
// exact ID, or "all" followed by "yes", so it cannot be triggered by accident.
static int cmd_del(int argc, char **argv)
{
    bool all = argc >= 2 && !strcmp(argv[1], "all");
    if (argc < 2 || (all && (argc != 3 || strcmp(argv[2], "yes")))) {
        printf("usage: del <id> | del all yes   (deletes recordings that were NOT uploaded)\n");
        return 1;
    }
    if (recorder_state() != RECORDER_IDLE) {
        printf("busy: stop recording/playback first\n");
        return 1;
    }
    static del_ctx_t c;
    c.id = all ? NULL : argv[1];
    c.n = 0;
    recq_foreach(del_cb, &c);
    if (!c.n) {
        printf("no such recording\n");
        return 1;
    }
    for (int i = 0; i < c.n; i++) recq_delete(&c.list[i]);
    printf("deleted %d recording(s); ~%.0f s now fit\n", c.n, recorder_remaining_s());
    g_app.redraw = true;
    return 0;
}

static int cmd_reboot(int argc, char **argv)
{
    esp_restart();
    return 0;
}

void console_start(void)
{
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t cfg = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    cfg.prompt = "gravador> ";
    esp_console_dev_usb_serial_jtag_config_t dev = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    if (esp_console_new_repl_usb_serial_jtag(&dev, &cfg, &repl) != ESP_OK) {
        ESP_LOGE(TAG, "console unavailable");
        return;
    }
    esp_console_register_help_command();
    const esp_console_cmd_t cmds[] = {
        { .command = "time", .help = "Show or set local time: time YYYY-MM-DD HH:MM:SS", .func = cmd_time },
        { .command = "i2c", .help = "Scan the I2C bus", .func = cmd_i2c },
        { .command = "sensors", .help = "Read SHTC3 and battery voltage", .func = cmd_sensors },
        { .command = "rec", .help = "Record a note: rec [seconds]", .func = cmd_rec },
        { .command = "stop", .help = "Stop recording or playback", .func = cmd_stop },
        { .command = "play", .help = "Play the latest recording on the speaker", .func = cmd_play },
        { .command = "gain", .help = "Mic gain in dB: gain [0-42]", .func = cmd_gain },
        { .command = "volume", .help = "Speaker volume: volume [0-100]", .func = cmd_volume },
        { .command = "list", .help = "List recordings and their state", .func = cmd_list },
        { .command = "wav", .help = "Send the latest recording (use tools/wav_dump.py)", .func = cmd_wav },
        { .command = "del", .help = "Delete recordings: del <id> | del all yes", .func = cmd_del },
        { .command = "wifi", .help = "Set Wi-Fi: wifi <ssid> [password]", .func = cmd_wifi },
        { .command = "server", .help = "Set backend URL: server http://<host>:<port>", .func = cmd_server },
        { .command = "token", .help = "Set the device token: token <token>", .func = cmd_token },
        { .command = "net", .help = "Show network settings and sync state", .func = cmd_net },
        { .command = "sync", .help = "Sync now", .func = cmd_sync },
        { .command = "lang", .help = "Screen and setup page language: lang [en|pt]", .func = cmd_lang },
        { .command = "sleep", .help = "Deep sleep now: sleep [wake_after_s]", .func = cmd_sleep },
        { .command = "portal", .help = "Open/close the setup portal (same as BOOT 5 s)", .func = cmd_portal },
        { .command = "reboot", .help = "Reboot the device", .func = cmd_reboot },
    };
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); i++) esp_console_cmd_register(&cmds[i]);
    esp_console_start_repl(repl);
}
