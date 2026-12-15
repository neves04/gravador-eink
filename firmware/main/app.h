#pragma once
#include <stdbool.h>
#include <stdint.h>

#define APP_TZ "WET0WEST,M3.5.0/1,M10.5.0"  // Europe/Lisbon

// Estado partilhado entre o loop principal e a consola série.
typedef struct {
    uint8_t i2c_found[16];
    int i2c_count;
    bool rtc_ok;          // RTC responde
    bool time_valid;      // hora acertada
    bool shtc3_ok;
    float temp_c, rh;
    int vbat_mv;
    uint32_t flash_mb, psram_mb;
    volatile bool redraw; // pedido de redesenho (ex.: hora acertada pela consola)
} app_state_t;

extern app_state_t g_app;

void console_start(void);
void app_read_sensors(void);
void app_i2c_scan(void);
