#pragma once
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

// Formato das gravações: 16 kHz, 16-bit, mono.
#define AUDIO_RATE        16000
#define AUDIO_CHUNK       320      // frames por leitura (20 ms)

// Valores por omissão, fáceis de mudar (também ajustáveis pela consola: ganho / volume).
#define AUDIO_MIC_GAIN_DB_DEFAULT 30.0f  // ganho do PGA do ES8311 (0..~42 dB)
#define AUDIO_VOLUME_DEFAULT      70     // 0..100

// Cria I2S e objetos do codec. O rail de áudio fica desligado até gravar/tocar.
esp_err_t audio_init(void);

// Uma sessão de cada vez: gravar OU tocar.
esp_err_t audio_rec_start(void);
// Lê exatamente 'frames' amostras mono (bloqueia ~frames/16 ms).
esp_err_t audio_rec_read(int16_t *mono, size_t frames);
void audio_rec_stop(void);

esp_err_t audio_play_start(void);
esp_err_t audio_play_write(const int16_t *mono, size_t frames);
void audio_play_stop(void);

void audio_set_mic_gain(float db);
float audio_mic_gain(void);
void audio_set_volume(int vol);
int audio_volume(void);
