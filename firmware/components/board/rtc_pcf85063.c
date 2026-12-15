// Minimal PCF85063A driver (NXP datasheet, registers 0x00..0x0A).
#include "rtc_pcf85063.h"
#include "board_i2c.h"
#include "board_pins.h"

#include <sys/time.h>
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define REG_CTRL1   0x00
#define REG_SECONDS 0x04  // bit 7 = OS (oscillator stopped)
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
    // Reject anything that is not valid BCD in range: a disturbed bus once
    // returned 0x42 in every register and that must never become the clock.
    static const uint8_t mask[7] = { 0x7F, 0x7F, 0x3F, 0x3F, 0x07, 0x1F, 0xFF };
    static const uint8_t lo[7] = { 0, 0, 0, 1, 0, 1, 0 }, hi[7] = { 59, 59, 23, 31, 6, 12, 99 };
    for (int i = 0; i < 7; i++) {
        uint8_t v = r[i] & mask[i];
        if ((v & 0x0F) > 9 || (v >> 4) > 9) return ESP_ERR_INVALID_RESPONSE;
        uint8_t b = (i == 4) ? v : bcd2bin(v);
        if (b < lo[i] || b > hi[i]) return ESP_ERR_INVALID_RESPONSE;
    }
    *valid = !(r[0] & 0x80);
    *t = (struct tm){
        .tm_sec = bcd2bin(r[0] & 0x7F),
        .tm_min = bcd2bin(r[1] & 0x7F),
        .tm_hour = bcd2bin(r[2] & 0x3F),  // 24 h mode (default)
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
        bin2bcd(t->tm_sec) & 0x7F,  // clears OS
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

static const char *s_boot_status = "not read";

const char *pcf85063_boot_status(void) { return s_boot_status; }

bool pcf85063_to_system(void)
{
    struct tm t;
    bool valid = false;
    esp_err_t err = ESP_FAIL;
    // A reset in the middle of an I2C transaction can leave a slave holding SDA low:
    // reset the bus and retry before giving up.
    // Reads right after boot have occasionally come back with the OS bit set even
    // though a later read shows it clear, so an "invalid" result is retried too.
    for (int i = 0; i < 4; i++) {
        if (i) {
            if (err != ESP_OK) i2c_master_bus_reset(board_i2c_bus());
            vTaskDelay(pdMS_TO_TICKS(20));
        }
        err = pcf85063_read(&t, &valid);
        if (err == ESP_OK && valid) {
            if (i) ESP_LOGW(TAG, "RTC read ok after %d retries", i);
            break;
        }
    }
    if (err != ESP_OK) {
        s_boot_status = "RTC not responding";
        ESP_LOGE(TAG, "RTC not responding: %s", esp_err_to_name(err));
        return false;
    }
    if (!valid) {
        s_boot_status = "oscillator-stop flag set";
        ESP_LOGW(TAG, "RTC time not trusted (OS flag): %04d-%02d-%02d %02d:%02d:%02d",
                 t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec);
        return false;
    }
    if (t.tm_year < 125) {
        s_boot_status = "year before 2025";
        ESP_LOGW(TAG, "RTC time not set (year %d)", t.tm_year + 1900);
        return false;
    }
    s_boot_status = "ok";
    // Days since 1970 (days_from_civil algorithm); avoids depending on timegm/TZ.
    int y = t.tm_year + 1900, m = t.tm_mon + 1;
    if (m <= 2) { y--; m += 12; }
    long days = 365L * y + y / 4 - y / 100 + y / 400 + (153 * (m - 3) + 2) / 5 + t.tm_mday - 719469;
    struct timeval tv = { .tv_sec = days * 86400 + t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec };
    settimeofday(&tv, NULL);
    ESP_LOGI(TAG, "system time set from RTC: %04d-%02d-%02d %02d:%02d:%02d UTC",
             t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec);
    return true;
}
