#pragma once
#include <stdbool.h>
#include <stdint.h>

#define APP_TZ "WET0WEST,M3.5.0/1,M10.5.0"  // Europe/Lisbon

// State shared between the main loop and the serial console.
typedef struct {
    uint8_t i2c_found[16];
    int i2c_count;
    bool rtc_ok;          // RTC answers
    bool time_valid;      // clock has been set
    bool shtc3_ok;
    float temp_c, rh;
    int vbat_mv;
    uint32_t flash_mb, psram_mb;
    volatile bool redraw; // redraw request (e.g. time set from the console)
} app_state_t;

extern app_state_t g_app;

void console_start(void);
void app_read_sensors(void);
void app_i2c_scan(void);
// Deep sleep now (as PWR 5 s); wake_in_s > 0 also wakes up by timer. Does not return.
void app_sleep(int wake_in_s);
