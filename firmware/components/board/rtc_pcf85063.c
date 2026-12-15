// Driver mínimo do PCF85063A (datasheet NXP, registos 0x00..0x0A).
#include "rtc_pcf85063.h"
#include "board_i2c.h"
#include "board_pins.h"

#include <sys/time.h>
#include "esp_log.h"

#define REG_CTRL1   0x00
#define REG_SECONDS 0x04  // bit7 = OS (oscilador parou)
#define CTRL1_STOP  0x20

static const char *TAG = "rtc";
static i2c_master_dev_handle_t s_dev;

static uint8_t bcd2bin(uint8_t v) { return (v >> 4) * 10 + (v & 0x0F); }
static uint8_t bin2bcd(uint8_t v) { return ((v / 10) << 4) | (v % 10); }

static esp_err_t wr(uint8_t reg, const uint8_t *d, size_t n)
{
    uint8_t buf[8];
    buf[0] = reg;
    for (size_t i = 0; i < n; i++) buf[i + 1] = d[i];
    return i2c_master_transmit(s_dev, buf, n + 1, 100);
}

esp_err_t pcf85063_init(void)
{
    if (s_dev) return ESP_OK;
    return board_i2c_add(PCF85063_ADDR, &s_dev);
}

esp_err_t pcf85063_read(struct tm *t, bool *valid)
{
    uint8_t reg = REG_SECONDS, r[7];
    esp_err_t err = i2c_master_transmit_receive(s_dev, &reg, 1, r, 7, 100);
    if (err != ESP_OK) return err;
    *valid = !(r[0] & 0x80);
    *t = (struct tm){
        .tm_sec = bcd2bin(r[0] & 0x7F),
        .tm_min = bcd2bin(r[1] & 0x7F),
        .tm_hour = bcd2bin(r[2] & 0x3F),  // modo 24 h (omissão)
        .tm_mday = bcd2bin(r[3] & 0x3F),
        .tm_wday = r[4] & 0x07,
        .tm_mon = bcd2bin(r[5] & 0x1F) - 1,
        .tm_year = bcd2bin(r[6]) + 100,   // 2000..2099
        .tm_isdst = 0,
    };
    return ESP_OK;
}

esp_err_t pcf85063_write(const struct tm *t)
{
    uint8_t stop = CTRL1_STOP, run = 0;
    uint8_t d[7] = {
        bin2bcd(t->tm_sec) & 0x7F,  // limpa OS
        bin2bcd(t->tm_min),
        bin2bcd(t->tm_hour),
        bin2bcd(t->tm_mday),
        t->tm_wday & 0x07,
        bin2bcd(t->tm_mon + 1),
        bin2bcd(t->tm_year - 100),
    };
    esp_err_t err = wr(REG_CTRL1, &stop, 1);
    if (err == ESP_OK) err = wr(REG_SECONDS, d, 7);
    esp_err_t err2 = wr(REG_CTRL1, &run, 1);
    return err != ESP_OK ? err : err2;
}

bool pcf85063_to_system(void)
{
    struct tm t;
    bool valid;
    if (pcf85063_read(&t, &valid) != ESP_OK) {
        ESP_LOGE(TAG, "RTC não responde");
        return false;
    }
    if (!valid || t.tm_year < 125) {
        ESP_LOGW(TAG, "hora do RTC inválida (oscilador parado ou nunca acertado)");
        return false;
    }
    // Dias desde 1970 (algoritmo days_from_civil); evita depender de timegm/TZ.
    int y = t.tm_year + 1900, m = t.tm_mon + 1;
    if (m <= 2) { y--; m += 12; }
    long days = 365L * y + y / 4 - y / 100 + y / 400 + (153 * (m - 3) + 2) / 5 + t.tm_mday - 719469;
    struct timeval tv = { .tv_sec = days * 86400 + t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec };
    settimeofday(&tv, NULL);
    ESP_LOGI(TAG, "hora do sistema acertada pelo RTC: %04d-%02d-%02d %02d:%02d:%02d UTC",
             t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec);
    return true;
}
