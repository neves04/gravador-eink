#include "wavfile.h"

#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void put_le(uint8_t *p, uint32_t v, int n)
{
    for (int i = 0; i < n; i++) p[i] = v >> (8 * i);
}

static void make_header(uint8_t h[WAV_HEADER_SIZE], uint32_t rate, uint32_t data_bytes)
{
    memset(h, 0, WAV_HEADER_SIZE);
    memcpy(h, "RIFF", 4);
    memcpy(h + 8, "WAVEfmt ", 8);
    memcpy(h + 36, "data", 4);
    put_le(h + 4, 36 + data_bytes, 4);
    put_le(h + 16, 16, 4);
    put_le(h + 20, 1, 2);         // PCM
    put_le(h + 22, 1, 2);         // mono
    put_le(h + 24, rate, 4);
    put_le(h + 28, rate * 2, 4);
    put_le(h + 32, 2, 2);
    put_le(h + 34, 16, 2);
    put_le(h + 40, data_bytes, 4);
}

static esp_err_t write_header(FILE *f, uint32_t rate, uint32_t data_bytes)
{
    uint8_t h[WAV_HEADER_SIZE];
    make_header(h, rate, data_bytes);
    long pos = ftell(f);
    if (fseek(f, 0, SEEK_SET) != 0 || fwrite(h, 1, sizeof(h), f) != sizeof(h)) return ESP_FAIL;
    if (pos > 0 && fseek(f, pos, SEEK_SET) != 0) return ESP_FAIL;
    return ESP_OK;
}

esp_err_t wav_open(wav_writer_t *w, const char *path, uint32_t rate)
{
    *w = (wav_writer_t){ .rate = rate };
    w->f = fopen(path, "wb");
    if (!w->f) return ESP_FAIL;
    setvbuf(w->f, NULL, _IOFBF, 16 * 1024);
    return write_header(w->f, rate, 0);
}

esp_err_t wav_write(wav_writer_t *w, const void *pcm, size_t bytes)
{
    if (fwrite(pcm, 1, bytes, w->f) != bytes) return ESP_FAIL;
    w->data_bytes += bytes;
    return ESP_OK;
}

esp_err_t wav_sync(wav_writer_t *w)
{
    if (write_header(w->f, w->rate, w->data_bytes) != ESP_OK) return ESP_FAIL;
    if (fflush(w->f) != 0 || fsync(fileno(w->f)) != 0) return ESP_FAIL;
    return ESP_OK;
}

esp_err_t wav_close(wav_writer_t *w)
{
    if (!w->f) return ESP_OK;
    esp_err_t err = wav_sync(w);
    if (fclose(w->f) != 0) err = ESP_FAIL;
    w->f = NULL;
    return err;
}

uint32_t wav_repair(const char *path)
{
    struct stat st;
    if (stat(path, &st) != 0 || st.st_size < WAV_HEADER_SIZE) return 0;
    uint32_t data = (st.st_size - WAV_HEADER_SIZE) & ~1u;  // whole samples only
    FILE *f = fopen(path, "r+b");
    if (!f) return 0;
    uint8_t h[WAV_HEADER_SIZE];
    uint32_t rate = 16000;
    if (fread(h, 1, sizeof(h), f) == sizeof(h) && !memcmp(h, "RIFF", 4)) {
        rate = h[24] | h[25] << 8 | h[26] << 16 | (uint32_t)h[27] << 24;
    }
    write_header(f, rate, data);
    fclose(f);
    return data;
}
