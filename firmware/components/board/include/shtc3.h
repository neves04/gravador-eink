#pragma once
#include <stdint.h>
#include "esp_err.h"

esp_err_t shtc3_init(uint16_t *id_out);
// Mede temperatura (°C) e humidade relativa (%). Volta a pôr o sensor a dormir.
esp_err_t shtc3_read(float *temp_c, float *rh);
