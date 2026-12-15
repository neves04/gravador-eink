#pragma once
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

// Recording format: 16 kHz, 16-bit, mono.
#define AUDIO_RATE        16000
#define AUDIO_CHUNK       320      // frames per read (20 ms)

// Defaults, easy to change (also adjustable from the console: ganho / volume).
#define AUDIO_MIC_GAIN_DB_DEFAULT 30.0f  // ES8311 PGA gain (0..~42 dB)
#define AUDIO_VOLUME_DEFAULT      70     // 0..100

// Creates I2S and codec objects. The audio rail stays off until recording/playing.
esp_err_t audio_init(void);

// One session at a time: record OR play.
esp_err_t audio_rec_start(void);
// Reads exactly 'frames' mono samples (blocks ~frames/16 ms).
esp_err_t audio_rec_read(int16_t *mono, size_t frames);
void audio_rec_stop(void);

esp_err_t audio_play_start(void);
esp_err_t audio_play_write(const int16_t *mono, size_t frames);
void audio_play_stop(void);

void audio_set_mic_gain(float db);
float audio_mic_gain(void);
void audio_set_volume(int vol);
int audio_volume(void);
