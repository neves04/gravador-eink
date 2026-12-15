#pragma once
#include <stdint.h>
#include "esp_err.h"

esp_err_t shtc3_init(uint16_t *id_out);
// Measures temperature (°C) and relative humidity (%), then puts the sensor back to sleep.
esp_err_t shtc3_read(float *temp_c, float *rh);
