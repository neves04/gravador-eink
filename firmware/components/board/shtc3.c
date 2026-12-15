// Driver mínimo do Sensirion SHTC3 (datasheet: comandos de 16 bits, CRC-8 0x31).
#include "shtc3.h"
#include "board_i2c.h"
#include "board_pins.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_rom_sys.h"

#define CMD_WAKEUP   0x3517
#define CMD_SLEEP    0xB098
#define CMD_ID       0xEFC8
#define CMD_MEAS_TF  0x7866  // T primeiro, modo normal, sem clock stretching

static const char *TAG = "shtc3";
static i2c_master_dev_handle_t s_dev;

static esp_err_t cmd(uint16_t c)
{
    uint8_t b[2] = { c >> 8, c & 0xFF };
    return i2c_master_transmit(s_dev, b, 2, 100);
}

static uint8_t crc8(const uint8_t *d, int n)
{
    uint8_t crc = 0xFF;
    for (int i = 0; i < n; i++) {
        crc ^= d[i];
        for (int b = 0; b < 8; b++) crc = (crc & 0x80) ? (crc << 1) ^ 0x31 : crc << 1;
    }
    return crc;
}

// Se o sensor já estiver acordado (ex.: logo após ligar), responde NACK ao wake-up.
// Isso é normal: ignora-se o erro e silencia-se o log do driver só nesta chamada.
static void wake(void)
{
    esp_log_level_t lvl = esp_log_level_get("i2c.master");
    esp_log_level_set("i2c.master", ESP_LOG_NONE);
    cmd(CMD_WAKEUP);
    esp_log_level_set("i2c.master", lvl);
    // vTaskDelay(1 tick) pode durar quase 0 µs; o SHTC3 precisa de até 240 µs.
    esp_rom_delay_us(300);
}

esp_err_t shtc3_init(uint16_t *id_out)
{
    esp_err_t err = s_dev ? ESP_OK : board_i2c_add(SHTC3_ADDR, &s_dev);
    if (err != ESP_OK) return err;
    wake();
    uint8_t r[3];
    err = cmd(CMD_ID);
    if (err == ESP_OK) err = i2c_master_receive(s_dev, r, 3, 100);
    if (err == ESP_OK && crc8(r, 2) != r[2]) err = ESP_ERR_INVALID_CRC;
    if (err == ESP_OK) {
        uint16_t id = (r[0] << 8) | r[1];
        if (id_out) *id_out = id;
        if ((id & 0x083F) != 0x0807) ESP_LOGW(TAG, "ID inesperado 0x%04x", id);
    }
    cmd(CMD_SLEEP);
    return err;
}

esp_err_t shtc3_read(float *temp_c, float *rh)
{
    wake();
    esp_err_t err = cmd(CMD_MEAS_TF);
    if (err != ESP_OK) return err;
    vTaskDelay(pdMS_TO_TICKS(15));  // medição normal: máx. 12.1 ms
    uint8_t r[6];
    err = i2c_master_receive(s_dev, r, 6, 100);
    cmd(CMD_SLEEP);
    if (err != ESP_OK) return err;
    if (crc8(r, 2) != r[2] || crc8(r + 3, 2) != r[5]) return ESP_ERR_INVALID_CRC;
    *temp_c = -45.0f + 175.0f * ((r[0] << 8) | r[1]) / 65536.0f;
    *rh = 100.0f * ((r[3] << 8) | r[4]) / 65536.0f;
    return ESP_OK;
}
