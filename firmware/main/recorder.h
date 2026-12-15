#pragma once
// Persistent recording: microphone -> PSRAM ring buffer -> WAV file (SD or flash).
#include <stdbool.h>
#include "esp_err.h"
#include "recq.h"

typedef enum { RECORDER_IDLE, RECORDER_RECORDING, RECORDER_FINISHING, RECORDER_PLAYING } recorder_state_t;

esp_err_t recorder_init(void);
recorder_state_t recorder_state(void);
// ESP_ERR_NO_MEM: no space; ESP_ERR_INVALID_STATE: already busy.
esp_err_t recorder_start(void);
void recorder_stop(void);           // stops recording/playback and waits for the file to close
esp_err_t recorder_play_latest(void);
int recorder_level(void);           // 0..100
float recorder_elapsed_s(void);
const char *recorder_target(void);  // "SD" or "Flash" (current recording)
float recorder_remaining_s(void);   // seconds that still fit in the current target
// Last error message for the UI (pt-PT, e.g. "Sem espaço"), or NULL. Read-and-clear.
const char *recorder_take_error(void);
