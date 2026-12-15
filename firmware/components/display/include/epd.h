#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#define EPD_W 200
#define EPD_H 200
#define EPD_FB_SIZE (EPD_W * EPD_H / 8)  // 1 bit/pixel, bit a 1 = branco

// Liga o rail do painel, configura SPI e inicializa o SSD1681.
esp_err_t epd_init(void);
// Mostra o framebuffer. full=true: refresh completo (~2 s, limpa ghosting);
// full=false: refresh parcial (~0.4 s). O primeiro refresh após init é sempre completo.
esp_err_t epd_show(const uint8_t *fb, bool full);
// Põe o controlador em deep sleep e corta o rail. A imagem fica no ecrã.
void epd_sleep(void);
