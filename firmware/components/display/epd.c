// Driver SSD1681 (painel 200x200 P/B) usando as waveforms OTP do próprio painel.
// Sequência baseada no datasheet SSD1681 (Solomon Systech) e confirmada contra
// a ordem de inicialização do exemplo oficial Waveshare V2; não usamos LUTs custom.
#include "epd.h"
#include "board_pins.h"
#include "board_power.h"

#include <string.h>
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "epd";
static spi_device_handle_t s_spi;
static uint8_t *s_prev;      // o que está atualmente no ecrã (para RAM "antiga" 0x26)
static uint8_t *s_dma;       // buffer DMA para envio
static bool s_need_full = true;
static bool s_awake;

static esp_err_t wait_busy(int timeout_ms)
{
    int t = 0;
    while (gpio_get_level(PIN_EPD_BUSY) == 1) {
        if (t >= timeout_ms) {
            ESP_LOGE(TAG, "BUSY preso a HIGH após %d ms (rail do painel ligado?)", t);
            return ESP_ERR_TIMEOUT;
        }
        vTaskDelay(pdMS_TO_TICKS(5));
        t += 5;
    }
    return ESP_OK;
}

static void spi_tx(const uint8_t *d, size_t n, bool is_data)
{
    gpio_set_level(PIN_EPD_DC, is_data);
    gpio_set_level(PIN_EPD_CS, 0);
    spi_transaction_t t = { .length = n * 8, .tx_buffer = d };
    ESP_ERROR_CHECK(spi_device_polling_transmit(s_spi, &t));
    gpio_set_level(PIN_EPD_CS, 1);
}

static void cmd(uint8_t c) { spi_tx(&c, 1, false); }

static void cmd_data(uint8_t c, const uint8_t *d, size_t n)
{
    cmd(c);
    for (size_t i = 0; i < n; i++) spi_tx(&d[i], 1, true);
}

#define CMD(c, ...) do { const uint8_t _d[] = { __VA_ARGS__ }; cmd_data(c, _d, sizeof(_d)); } while (0)

static void write_ram(uint8_t ram_cmd, const uint8_t *fb)
{
    CMD(0x4E, 0x00);         // contador X
    CMD(0x4F, 0x00, 0x00);   // contador Y
    cmd(ram_cmd);
    memcpy(s_dma, fb, EPD_FB_SIZE);
    spi_tx(s_dma, EPD_FB_SIZE, true);
}

static esp_err_t controller_init(void)
{
    gpio_set_level(PIN_EPD_RST, 0);
    vTaskDelay(pdMS_TO_TICKS(10));
    gpio_set_level(PIN_EPD_RST, 1);
    vTaskDelay(pdMS_TO_TICKS(10));
    esp_err_t err = wait_busy(1000);
    if (err) return err;

    cmd(0x12);  // SWRESET
    if ((err = wait_busy(1000))) return err;
    CMD(0x01, 0xC7, 0x00, 0x00);        // 200 gates, varrimento normal
    CMD(0x11, 0x03);                    // X+, Y+
    CMD(0x44, 0x00, (EPD_W / 8) - 1);   // janela X em bytes
    CMD(0x45, 0x00, 0x00, (EPD_H - 1) & 0xFF, (EPD_H - 1) >> 8);
    CMD(0x3C, 0x05);                    // borda: segue LUT (branco)
    CMD(0x18, 0x80);                    // sensor de temperatura interno
    s_awake = true;
    return wait_busy(1000);
}

esp_err_t epd_init(void)
{
    if (!s_spi) {
        s_prev = heap_caps_malloc(EPD_FB_SIZE, MALLOC_CAP_DEFAULT);
        s_dma = heap_caps_malloc(EPD_FB_SIZE, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
        if (!s_prev || !s_dma) return ESP_ERR_NO_MEM;
        memset(s_prev, 0xFF, EPD_FB_SIZE);

        gpio_config_t out = {
            .pin_bit_mask = (1ULL << PIN_EPD_RST) | (1ULL << PIN_EPD_DC) | (1ULL << PIN_EPD_CS),
            .mode = GPIO_MODE_OUTPUT,
        };
        gpio_config(&out);
        gpio_set_level(PIN_EPD_CS, 1);
        gpio_set_level(PIN_EPD_RST, 1);
        gpio_config_t in = { .pin_bit_mask = 1ULL << PIN_EPD_BUSY, .mode = GPIO_MODE_INPUT };
        gpio_config(&in);

        spi_bus_config_t bus = {
            .mosi_io_num = PIN_EPD_MOSI,
            .miso_io_num = -1,
            .sclk_io_num = PIN_EPD_SCLK,
            .quadwp_io_num = -1,
            .quadhd_io_num = -1,
            .max_transfer_sz = EPD_FB_SIZE,
        };
        ESP_ERROR_CHECK(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO));
        spi_device_interface_config_t dev = {
            .clock_speed_hz = 20 * 1000 * 1000,  // SSD1681: escrita até 20 MHz
            .mode = 0,
            .spics_io_num = -1,                  // CS manual: um comando + dados por bloco
            .queue_size = 1,
        };
        ESP_ERROR_CHECK(spi_bus_add_device(SPI2_HOST, &dev, &s_spi));
    }
    power_epd(true);
    vTaskDelay(pdMS_TO_TICKS(20));
    s_need_full = true;
    esp_err_t err = controller_init();
    if (err == ESP_OK) ESP_LOGI(TAG, "SSD1681 pronto");
    return err;
}

esp_err_t epd_show(const uint8_t *fb, bool full)
{
    esp_err_t err;
    if (!s_awake) {  // painel foi posto a dormir: rail cortado, RAM perdida
        power_epd(true);
        vTaskDelay(pdMS_TO_TICKS(20));
        s_need_full = true;
        if ((err = controller_init())) return err;
    }
    full = full || s_need_full;
    int64_t t0 = esp_log_timestamp();
    if (full) {
        CMD(0x3C, 0x05);
        write_ram(0x24, fb);
        write_ram(0x26, fb);
        CMD(0x22, 0xF7);  // modo 1 (completo), desliga analógico no fim
    } else {
        CMD(0x3C, 0x80);
        write_ram(0x26, s_prev);
        write_ram(0x24, fb);
        CMD(0x22, 0xFF);  // modo 2 (parcial), desliga analógico no fim
    }
    cmd(0x20);
    err = wait_busy(5000);
    if (err == ESP_OK) {
        memcpy(s_prev, fb, EPD_FB_SIZE);
        s_need_full = false;
        ESP_LOGD(TAG, "refresh %s em %ld ms", full ? "completo" : "parcial",
                 (long)(esp_log_timestamp() - t0));
    } else {
        s_need_full = true;
    }
    return err;
}

void epd_sleep(void)
{
    if (s_awake) {
        CMD(0x10, 0x01);  // deep sleep modo 1
        vTaskDelay(pdMS_TO_TICKS(5));
        s_awake = false;
    }
    power_epd(false);
}
