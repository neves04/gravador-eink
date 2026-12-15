#pragma once
// Fila persistente de gravações. Cada gravação tem dois ficheiros na mesma pasta:
//   <id>.wav   o áudio
//   <id>.meta  estado em texto "chave=valor" (escrito de forma atómica)
// O ID é único: AAAAMMDD-HHMMSS-NNNN (hora UTC do RTC + contador persistente em NVS).
// Uma gravação só é apagada depois de o backend confirmar a receção com checksum (Fase 5).
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

typedef enum {
    REC_RECORDING = 0,  // a ser escrita (ou interrompida por crash/falta de energia)
    REC_PENDING,        // fechada, à espera de envio
    REC_SENT,           // enviada, à espera de confirmação
    REC_CONFIRMED,      // o backend confirmou: pode ser apagada quando faltar espaço
} rec_state_t;

typedef struct {
    char id[32];
    char dir[16];        // "/sdcard/rec" ou "/flash/rec"
    rec_state_t state;
    uint32_t bytes;      // bytes de áudio (sem cabeçalho)
    int64_t started;     // epoch UTC (0 se a hora era desconhecida)
    uint32_t dur_ms;
    int attempts;        // tentativas de envio falhadas
} rec_meta_t;

// Recuperação no arranque: gravações em REC_RECORDING passam a REC_PENDING com
// o cabeçalho WAV corrigido; WAV sem .meta ganham um.
esp_err_t recq_init(void);
// Cria uma nova gravação (estado REC_RECORDING) no diretório ativo.
esp_err_t recq_create(const char *dir, int64_t started_utc, rec_meta_t *out);
esp_err_t recq_save(const rec_meta_t *m);
void recq_wav_path(const rec_meta_t *m, char *buf, size_t len);
// Número de gravações por enviar (PENDING + SENT), em todos os diretórios.
int recq_pending_count(void);
// Percorre todas as gravações; parar devolvendo false no callback.
void recq_foreach(bool (*cb)(const rec_meta_t *m, void *arg), void *arg);
// Última gravação criada (para ouvir/enviar por série). false se não há.
bool recq_latest(rec_meta_t *out);
const char *recq_state_name(rec_state_t s);
