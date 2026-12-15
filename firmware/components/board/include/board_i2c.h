#pragma once
#include <stdint.h>
#include "driver/i2c_master.h"

// Barramento I2C partilhado (ES8311, PCF85063, SHTC3).
esp_err_t board_i2c_init(void);
i2c_master_bus_handle_t board_i2c_bus(void);
esp_err_t board_i2c_add(uint8_t addr, i2c_master_dev_handle_t *out);
// Preenche 'found' com os endereços que responderam; devolve quantos.
int board_i2c_scan(uint8_t *found, int max);
