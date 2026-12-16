#include "recorder.h"
#include "lang.h"
#include "app.h"
#include "audio.h"
#include "storage.h"
#include "wavfile.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/stream_buffer.h"
#include "freertos/task.h"

#define RING_SECONDS    10                       // slack for card/flash stalls
#define RING_BYTES      (RING_SECONDS * AUDIO_RATE * 2)
#define WRITE_CHUNK     8192
#define SYNC_EVERY_B    (2 * AUDIO_RATE * 2)     // header + fsync every 2 s: lose at most ~2 s
#define RESERVE_BYTES   (64 * 1024)              // filesystem headroom
#define MIN_FREE_BYTES  (RESERVE_BYTES + AUDIO_RATE * 2 * 2)  // at least 2 s

static const char *TAG = "rec";

static StreamBufferHandle_t s_ring;
static volatile recorder_state_t s_state;
static volatile bool s_stop_capture, s_capture_done, s_stop_play;
static volatile int s_level;
static volatile uint32_t s_captured;      // bytes captured in this recording
static volatile uint32_t s_overflow;      // bytes dropped because the ring was full
static uint64_t s_limit_bytes;            // most that fits in the target
static const char *s_target = "Flash";
static const char *s_error;
static rec_meta_t s_meta;

static void set_level(const int16_t *x, size_t n)
{
    int peak = 0;
    for (size_t i = 0; i < n; i++) {
        int a = abs(x[i]);
        if (a > peak) peak = a;
    }
    float db = peak > 0 ? 20.0f * log10f(peak / 32768.0f) : -60.0f;
    int lvl = (int)((db + 60.0f) * 100.0f / 60.0f);
    s_level = lvl < 0 ? 0 : lvl > 100 ? 100 : lvl;
}

// Core 1, high priority: only reads I2S and pushes into the ring. Never touches files.
static void capture_task(void *arg)
{
    static int16_t chunk[AUDIO_CHUNK];
    while (!s_stop_capture) {
        if (audio_rec_read(chunk, AUDIO_CHUNK) != ESP_OK) {
            s_error = L("Microphone error", "Erro no microfone");
            break;
        }
        set_level(chunk, AUDIO_CHUNK);
        size_t sent = xStreamBufferSend(s_ring, chunk, sizeof(chunk), 0);
        if (sent < sizeof(chunk)) {
            s_overflow += sizeof(chunk) - sent;
        }
        s_captured += sent;
    }
    audio_rec_stop();
    s_level = 0;
    s_capture_done = true;
    vTaskDelete(NULL);
}

// Core 0, medium priority: drains the ring into the file.
static void writer_task(void *arg)
{
    uint8_t *buf = heap_caps_malloc(WRITE_CHUNK, MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA);
    char path[64];
    recq_wav_path(&s_meta, path, sizeof(path));
    wav_writer_t w;
    bool ok = buf && wav_open(&w, path, AUDIO_RATE) == ESP_OK;
    if (!ok) s_error = L("Cannot create file", "Erro a criar ficheiro");
    uint32_t since_sync = 0;

    while (ok) {
        size_t n = xStreamBufferReceive(s_ring, buf, WRITE_CHUNK, pdMS_TO_TICKS(100));
        if (n) {
            if (wav_write(&w, buf, n) != ESP_OK) {
                s_error = storage_has_sd() ? L("Card error", "Erro no cartão") : L("Flash error", "Erro na flash");
                ok = false;
                break;
            }
            since_sync += n;
            if (since_sync >= SYNC_EVERY_B) {
                since_sync = 0;
                if (wav_sync(&w) != ESP_OK) { s_error = L("Write error", "Erro a gravar"); ok = false; break; }
            }
            if (w.data_bytes >= s_limit_bytes && !s_stop_capture) {
                s_error = L("No space left", "Sem espaço");
                s_stop_capture = true;
            }
        } else if (s_capture_done) {
            break;  // ring empty and capture finished
        }
    }
    s_stop_capture = true;
    while (!s_capture_done) vTaskDelay(pdMS_TO_TICKS(10));
    // Write whatever is left in the ring (if the file is still good).
    size_t n;
    while (ok && (n = xStreamBufferReceive(s_ring, buf, WRITE_CHUNK, 0)) > 0) {
        if (wav_write(&w, buf, n) != ESP_OK) ok = false;
    }
    xStreamBufferReset(s_ring);

    uint32_t bytes = w.f ? w.data_bytes : 0;
    if (w.f && wav_close(&w) != ESP_OK && !s_error) s_error = L("Cannot close file", "Erro a fechar ficheiro");
    free(buf);

    if (bytes == 0) {  // nothing useful: don't leave junk in the queue
        unlink(path);
        char meta[64];
        snprintf(meta, sizeof(meta), "%s/%s.meta", s_meta.dir, s_meta.id);
        unlink(meta);
        ESP_LOGW(TAG, "empty recording discarded");
    } else {
        s_meta.bytes = bytes;
        s_meta.dur_ms = (uint64_t)bytes * 1000 / (AUDIO_RATE * 2);
        s_meta.state = REC_PENDING;
        if (recq_save(&s_meta) != ESP_OK) ESP_LOGE(TAG, "failed to save meta for %s", s_meta.id);
        ESP_LOGI(TAG, "%s: %.1f s in %s%s", s_meta.id, s_meta.dur_ms / 1000.0, s_meta.dir,
                 s_overflow ? " (WARNING: audio dropped, ring buffer full)" : "");
    }
    if (s_overflow) ESP_LOGE(TAG, "dropped %lu audio bytes (slow writes)", (unsigned long)s_overflow);
    s_state = RECORDER_IDLE;
    vTaskDelete(NULL);
}

esp_err_t recorder_init(void)
{
    uint8_t *storage = heap_caps_malloc(RING_BYTES + 1, MALLOC_CAP_SPIRAM);
    static StaticStreamBuffer_t sb;
    if (!storage) return ESP_ERR_NO_MEM;
    s_ring = xStreamBufferCreateStatic(RING_BYTES, 1, storage, &sb);
    return audio_init();
}

recorder_state_t recorder_state(void) { return s_state; }

esp_err_t recorder_start(void)
{
    if (s_state != RECORDER_IDLE) return ESP_ERR_INVALID_STATE;
    const char *dir = storage_active_root();
    uint64_t free_b = storage_free_bytes(dir);
    if (free_b < MIN_FREE_BYTES) {
        s_error = L("No space left", "Sem espaço");
        return ESP_ERR_NO_MEM;
    }
    s_limit_bytes = free_b - RESERVE_BYTES;
    s_target = storage_has_sd() ? "SD" : "Flash";

    int64_t now = g_app.time_valid ? (int64_t)time(NULL) : 0;
    if (recq_create(dir, now, &s_meta) != ESP_OK) {
        s_error = L("Cannot create file", "Erro a criar ficheiro");
        return ESP_FAIL;
    }
    esp_err_t err = audio_rec_start();
    if (err != ESP_OK) {
        s_error = L("Microphone error", "Erro no microfone");
        char meta[64];
        snprintf(meta, sizeof(meta), "%s/%s.meta", s_meta.dir, s_meta.id);
        unlink(meta);
        return err;
    }
    xStreamBufferReset(s_ring);
    s_stop_capture = s_capture_done = false;
    s_captured = s_overflow = 0;
    s_state = RECORDER_RECORDING;
    ESP_LOGI(TAG, "recording %s to %s (~%.0f s fit)", s_meta.id, dir,
             (double)s_limit_bytes / (AUDIO_RATE * 2));
    xTaskCreatePinnedToCore(writer_task, "rec_wr", 4096, NULL, 6, NULL, 0);
    xTaskCreatePinnedToCore(capture_task, "rec_cap", 3072, NULL, configMAX_PRIORITIES - 3, NULL, 1);
    return ESP_OK;
}

static void play_task(void *arg)
{
    char path[64];
    recq_wav_path(&s_meta, path, sizeof(path));
    FILE *f = fopen(path, "rb");
    static int16_t buf[AUDIO_CHUNK * 4];
    if (f && fseek(f, WAV_HEADER_SIZE, SEEK_SET) == 0) {
        size_t n;
        uint32_t done = 0;
        while (!s_stop_play && (n = fread(buf, 2, AUDIO_CHUNK * 4, f)) > 0) {
            set_level(buf, n);
            if (audio_play_write(buf, n) != ESP_OK) break;
            done += n * 2;
            s_captured = done;  // reused for elapsed time
        }
        vTaskDelay(pdMS_TO_TICKS(200));  // drain DMA before cutting the amplifier
    }
    if (f) fclose(f);
    audio_play_stop();
    s_level = 0;
    s_state = RECORDER_IDLE;
    vTaskDelete(NULL);
}

esp_err_t recorder_play_latest(void)
{
    if (s_state != RECORDER_IDLE) return ESP_ERR_INVALID_STATE;
    if (!recq_latest(&s_meta, true)) return ESP_ERR_NOT_FOUND;
    esp_err_t err = audio_play_start();
    if (err != ESP_OK) return err;
    s_stop_play = false;
    s_captured = 0;
    s_state = RECORDER_PLAYING;
    xTaskCreatePinnedToCore(play_task, "play", 4096, NULL, configMAX_PRIORITIES - 3, NULL, 1);
    return ESP_OK;
}

void recorder_stop(void)
{
    if (s_state == RECORDER_RECORDING) {
        s_state = RECORDER_FINISHING;
        s_stop_capture = true;
    } else if (s_state == RECORDER_PLAYING) {
        s_stop_play = true;
    }
    while (s_state != RECORDER_IDLE) vTaskDelay(pdMS_TO_TICKS(20));
}

int recorder_level(void) { return s_level; }

float recorder_elapsed_s(void) { return s_captured / (float)(AUDIO_RATE * 2); }

const char *recorder_target(void) { return s_target; }

float recorder_remaining_s(void)
{
    if (s_state == RECORDER_RECORDING) {
        uint64_t used = s_captured;
        return used >= s_limit_bytes ? 0 : (s_limit_bytes - used) / (float)(AUDIO_RATE * 2);
    }
    uint64_t f = storage_free_bytes(storage_active_root());
    return f > RESERVE_BYTES ? (f - RESERVE_BYTES) / (float)(AUDIO_RATE * 2) : 0;
}

const char *recorder_take_error(void)
{
    const char *e = s_error;
    s_error = NULL;
    return e;
}
