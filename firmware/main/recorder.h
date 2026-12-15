#pragma once
// Gravação persistente: microfone -> buffer em PSRAM -> ficheiro WAV (SD ou flash).
#include <stdbool.h>
#include "esp_err.h"
#include "recq.h"

typedef enum { RECORDER_IDLE, RECORDER_RECORDING, RECORDER_FINISHING, RECORDER_PLAYING } recorder_state_t;

esp_err_t recorder_init(void);
recorder_state_t recorder_state(void);
// ESP_ERR_NO_MEM: sem espaço; ESP_ERR_INVALID_STATE: já ocupado.
esp_err_t recorder_start(void);
void recorder_stop(void);           // pára gravação ou reprodução e espera que feche o ficheiro
esp_err_t recorder_play_latest(void);
int recorder_level(void);           // 0..100
float recorder_elapsed_s(void);
const char *recorder_target(void);  // "SD" ou "Flash" (gravação atual)
float recorder_remaining_s(void);   // tempo que ainda cabe no destino atual
// Última mensagem de erro (ex.: "Sem espaço"), ou NULL. Lê e limpa.
const char *recorder_take_error(void);
