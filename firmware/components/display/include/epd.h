#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#define EPD_W 200
#define EPD_H 200
#define EPD_FB_SIZE (EPD_W * EPD_H / 8)  // 1 bit per pixel, 1 = white

// Powers the panel rail, sets up SPI and initialises the SSD1681.
esp_err_t epd_init(void);
// Shows the framebuffer. full=true: full refresh (~2 s, clears ghosting);
// full=false: partial refresh (~0.4 s). The first refresh after init is always full.
esp_err_t epd_show(const uint8_t *fb, bool full);
// Puts the controller into deep sleep and cuts the rail. The image stays on screen.
void epd_sleep(void);
