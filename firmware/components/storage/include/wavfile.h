#pragma once
#include <stdint.h>
#include <stdio.h>
#include "esp_err.h"

#define WAV_HEADER_SIZE 44

// Streaming 16-bit mono WAV writer. The header is rewritten on every
// wav_sync(), so a crash leaves a file that is valid up to the last sync.
typedef struct {
    FILE *f;
    uint32_t data_bytes;
    uint32_t rate;
} wav_writer_t;

esp_err_t wav_open(wav_writer_t *w, const char *path, uint32_t rate);
esp_err_t wav_write(wav_writer_t *w, const void *pcm, size_t bytes);
esp_err_t wav_sync(wav_writer_t *w);   // update header + fsync
esp_err_t wav_close(wav_writer_t *w);

// Fixes the header of an interrupted WAV from the actual file size.
// Returns the number of valid audio bytes.
uint32_t wav_repair(const char *path);
