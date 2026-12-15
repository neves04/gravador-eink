#pragma once
#include <stdint.h>
#include <stdio.h>
#include "esp_err.h"

#define WAV_HEADER_SIZE 44

// Escrita de WAV 16-bit mono em streaming. O cabeçalho é reescrito em cada
// wav_sync(), por isso um crash deixa um ficheiro válido até ao último sync.
typedef struct {
    FILE *f;
    uint32_t data_bytes;
    uint32_t rate;
} wav_writer_t;

esp_err_t wav_open(wav_writer_t *w, const char *path, uint32_t rate);
esp_err_t wav_write(wav_writer_t *w, const void *pcm, size_t bytes);
esp_err_t wav_sync(wav_writer_t *w);   // atualiza cabeçalho + fsync
esp_err_t wav_close(wav_writer_t *w);

// Corrige o cabeçalho de um WAV interrompido a partir do tamanho real do ficheiro.
// Devolve os bytes de áudio válidos.
uint32_t wav_repair(const char *path);
