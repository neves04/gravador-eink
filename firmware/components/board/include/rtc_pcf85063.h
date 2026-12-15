#pragma once
#include <stdbool.h>
#include <time.h>
#include "esp_err.h"

// O RTC guarda sempre UTC. A conversão para hora local é feita pelo TZ do sistema.
esp_err_t pcf85063_init(void);
// Lê a hora (UTC). 'valid' fica false se o oscilador parou (perdeu alimentação).
esp_err_t pcf85063_read(struct tm *utc, bool *valid);
esp_err_t pcf85063_write(const struct tm *utc);
// Copia a hora do RTC para o relógio do sistema, se for válida.
bool pcf85063_to_system(void);
