// Consola série (USB-Serial-JTAG) para diagnóstico. Nunca imprime segredos.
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

#include <stdlib.h>
#include "esp_rom_crc.h"
#include "mbedtls/base64.h"
#include "rtc_pcf85063.h"

static const char *TAG = "console";

static int cmd_hora(int argc, char **argv)
{
    if (argc == 3) {
        struct tm lt = { .tm_isdst = -1 };
        if (sscanf(argv[1], "%d-%d-%d", &lt.tm_year, &lt.tm_mon, &lt.tm_mday) != 3 ||
            sscanf(argv[2], "%d:%d:%d", &lt.tm_hour, &lt.tm_min, &lt.tm_sec) != 3) {
            printf("formato: hora AAAA-MM-DD HH:MM:SS (hora local)\n");
            return 1;
        }
        lt.tm_year -= 1900;
        lt.tm_mon -= 1;
        time_t t = mktime(&lt);  // interpreta como hora local (TZ Lisboa)
        struct tm utc;
        gmtime_r(&t, &utc);
        if (pcf85063_write(&utc) != ESP_OK) {
            printf("erro a escrever no RTC\n");
            return 1;
        }
        struct timeval tv = { .tv_sec = t };
        settimeofday(&tv, NULL);
        g_app.time_valid = true;
        g_app.redraw = true;
    } else if (argc != 1) {
        printf("uso: hora [AAAA-MM-DD HH:MM:SS]\n");
        return 1;
    }
    struct tm r;
    bool valid;
    if (pcf85063_read(&r, &valid) == ESP_OK) {
        printf("RTC (UTC): %04d-%02d-%02d %02d:%02d:%02d %s\n", r.tm_year + 1900, r.tm_mon + 1,
               r.tm_mday, r.tm_hour, r.tm_min, r.tm_sec, valid ? "" : "(INVÁLIDA)");
    } else {
        printf("RTC não responde\n");
    }
    time_t now = time(NULL);
    char buf[40];
    strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S %Z", localtime(&now));
    printf("Sistema (local): %s\n", buf);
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

static int cmd_sensores(int argc, char **argv)
{
    app_read_sensors();
    printf("T=%.2f °C  RH=%.1f %%  VBAT=%d mV\n", g_app.temp_c, g_app.rh, g_app.vbat_mv);
    g_app.redraw = true;
    return 0;
}

static int cmd_ganho(int argc, char **argv)
{
    if (argc == 2) audio_set_mic_gain(strtof(argv[1], NULL));
    printf("ganho do microfone: %.1f dB\n", audio_mic_gain());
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

// Envia a última gravação (ficheiro WAV) em base64 entre marcadores. Usado por
// tools/wav_dump.py. Os logs ficam desligados durante o envio.
static int cmd_wav(int argc, char **argv)
{
    rec_meta_t m;
    if (recorder_state() == RECORDER_RECORDING || !recq_latest(&m)) {
        printf("sem gravação (ou ainda a gravar)\n");
        return 1;
    }
    char path[64];
    recq_wav_path(&m, path, sizeof(path));
    FILE *f = fopen(path, "rb");
    if (!f) {
        printf("não consegui abrir %s\n", path);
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

    esp_log_level_set("*", ESP_LOG_NONE);
    printf("\n=====WAV-INICIO %lu %08lx=====\n", (unsigned long)total, (unsigned long)crc);
    unsigned char out[80];
    while ((n = fread(buf, 1, sizeof(buf), f)) > 0) {
        for (size_t off = 0; off < n; off += 57) {  // 57 bytes -> 76 carateres
            size_t k = n - off > 57 ? 57 : n - off, olen;
            mbedtls_base64_encode(out, sizeof(out), &olen, buf + off, k);
            out[olen] = 0;
            puts((char *)out);
        }
    }
    fclose(f);
    printf("=====WAV-FIM=====\n");
    fflush(stdout);
    esp_log_level_set("*", ESP_LOG_INFO);
    return 0;
}

static int cmd_gravar(int argc, char **argv)
{
    esp_err_t err = recorder_start();
    if (err != ESP_OK) {
        const char *e = recorder_take_error();
        printf("não consegui gravar: %s\n", e ? e : esp_err_to_name(err));
        return 1;
    }
    g_app.redraw = true;
    if (argc == 2) {  // gravar N: pára sozinho ao fim de N segundos
        int secs = atoi(argv[1]);
        printf("a gravar %d s...\n", secs);
        vTaskDelay(pdMS_TO_TICKS(secs * 1000));
        recorder_stop();
        printf("feito\n");
    } else {
        printf("a gravar; 'parar' ou PWR para terminar\n");
    }
    return 0;
}

static int cmd_parar(int argc, char **argv)
{
    recorder_stop();
    return 0;
}

static int cmd_ouvir(int argc, char **argv)
{
    if (recorder_play_latest() != ESP_OK) {
        printf("nada para ouvir\n");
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

static int cmd_lista(int argc, char **argv)
{
    int n = 0;
    recq_foreach(list_cb, &n);
    printf("%d gravação(ões), %d por enviar | destino: %s, cabem ~%.0f s\n", n, recq_pending_count(),
           storage_active_root(), recorder_remaining_s());
    return 0;
}

static int cmd_reiniciar(int argc, char **argv)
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
        ESP_LOGE(TAG, "consola indisponível");
        return;
    }
    esp_console_register_help_command();
    const esp_console_cmd_t cmds[] = {
        { .command = "hora", .help = "Mostra ou acerta a hora local: hora AAAA-MM-DD HH:MM:SS", .func = cmd_hora },
        { .command = "i2c", .help = "Procura dispositivos no barramento I2C", .func = cmd_i2c },
        { .command = "sensores", .help = "Lê SHTC3 e tensão da bateria", .func = cmd_sensores },
        { .command = "gravar", .help = "Grava uma nota: gravar [segundos]", .func = cmd_gravar },
        { .command = "parar", .help = "Pára gravação ou reprodução", .func = cmd_parar },
        { .command = "ouvir", .help = "Toca a última gravação no altifalante", .func = cmd_ouvir },
        { .command = "ganho", .help = "Ganho do microfone em dB: ganho [0-42]", .func = cmd_ganho },
        { .command = "volume", .help = "Volume do altifalante: volume [0-100]", .func = cmd_volume },
        { .command = "lista", .help = "Lista as gravações e o estado de cada uma", .func = cmd_lista },
        { .command = "wav", .help = "Envia a última gravação (use tools/wav_dump.py)", .func = cmd_wav },
        { .command = "reiniciar", .help = "Reinicia o dispositivo", .func = cmd_reiniciar },
    };
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); i++) esp_console_cmd_register(&cmds[i]);
    esp_console_start_repl(repl);
}
