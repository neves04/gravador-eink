#pragma once
// Pinout da Waveshare ESP32-S3-ePaper-1.54 **V2**.
// Confirmado contra os exemplos oficiais V2 (repo gitee waveshare/ESP32-S3-ePaper-1.54,
// 02_Example/ESP-IDF/V2: epaper_config.h, port_power.cpp, codec_board/board_cfg.txt).
// Ver docs/hardware.md para as diferenças em relação ao pinout inicial.
#include "driver/gpio.h"

// --- Rails de energia ---
#define PIN_EPD_PWR      GPIO_NUM_6   // alimentação do painel: ATIVO LOW
#define PIN_AUDIO_PWR    GPIO_NUM_42  // alimentação do ES8311/amp: ATIVO LOW
#define PIN_VBAT_LATCH   GPIO_NUM_17  // mantém a bateria ligada: ATIVO HIGH

// --- E-paper SSD1681 (SPI) ---
#define PIN_EPD_BUSY     GPIO_NUM_8   // HIGH = ocupado
#define PIN_EPD_RST      GPIO_NUM_9
#define PIN_EPD_DC       GPIO_NUM_10
#define PIN_EPD_CS       GPIO_NUM_11
#define PIN_EPD_SCLK     GPIO_NUM_12
#define PIN_EPD_MOSI     GPIO_NUM_13

// --- Áudio ES8311 (I2S) ---
#define PIN_I2S_MCLK     GPIO_NUM_14
#define PIN_I2S_BCLK     GPIO_NUM_15
#define PIN_I2S_DIN      GPIO_NUM_16  // codec -> ESP (ASDOUT)
#define PIN_I2S_LRCK     GPIO_NUM_38
#define PIN_I2S_DOUT     GPIO_NUM_45  // ESP -> codec (DSDIN)
#define PIN_PA_EN        GPIO_NUM_46  // enable do amplificador
#define ES8311_ADDR      0x18

// --- I2C partilhado ---
#define PIN_I2C_SDA      GPIO_NUM_47
#define PIN_I2C_SCL      GPIO_NUM_48
#define PCF85063_ADDR    0x51
#define SHTC3_ADDR       0x70
#define PIN_RTC_INT      GPIO_NUM_5

// --- microSD (SDMMC 1-bit) ---
#define PIN_SD_CLK       GPIO_NUM_39
#define PIN_SD_CMD       GPIO_NUM_41
#define PIN_SD_D0        GPIO_NUM_40

// --- Botões (ambos ativos LOW, pull-up) ---
#define PIN_BTN_BOOT     GPIO_NUM_0   // strapping: não segurar no reset
#define PIN_BTN_PWR      GPIO_NUM_18

// --- Bateria ---
#define VBAT_ADC_UNIT    ADC_UNIT_1
#define VBAT_ADC_CHAN    ADC_CHANNEL_3  // GPIO4, divisor 1/2

#define PIN_LED          GPIO_NUM_3
