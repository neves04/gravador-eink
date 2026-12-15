#include "board_power.h"
#include "board_pins.h"

#include "driver/gpio.h"
#include "driver/usb_serial_jtag.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_log.h"

static const char *TAG = "power";
static bool s_audio_on;
static adc_oneshot_unit_handle_t s_adc;
static adc_cali_handle_t s_cali;

static void out_pin(gpio_num_t pin, int level)
{
    // Setting the level before enabling the output avoids a glitch on the rail.
    gpio_set_level(pin, level);
    gpio_config_t c = {
        .pin_bit_mask = 1ULL << pin,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    gpio_config(&c);
}

void power_init(void)
{
    // The latch may still be held from a previous deep sleep.
    gpio_hold_dis(PIN_VBAT_LATCH);
    gpio_hold_dis(PIN_AUDIO_PWR);
    gpio_hold_dis(PIN_EPD_PWR);
    out_pin(PIN_VBAT_LATCH, 1);
    out_pin(PIN_EPD_PWR, 1);    // off (active LOW)
    // The codec rail (GPIO42 -> AO3401 -> PAVCC) stays ON and latched with
    // gpio_hold, also across resets and deep sleep. When it drops (R73 pulls the
    // gate up whenever GPIO42 floats, e.g. during a chip reset), the ES8311 is
    // back-powered through the I2C pull-ups and disturbs the bus: every address
    // ACKs, reads return garbage and the PCF85063 ends up with its OS flag set.
    // The amplifier has its own switch (PIN_PA_EN), so idle draw is the codec in
    // standby. See docs/hardware.md.
    out_pin(PIN_AUDIO_PWR, 0);
    s_audio_on = true;
    gpio_hold_en(PIN_AUDIO_PWR);
    ESP_LOGI(TAG, "battery latch ON, codec rail ON, EPD rail OFF");
}

void power_epd(bool on)
{
    gpio_set_level(PIN_EPD_PWR, on ? 0 : 1);
}

void power_audio(bool on)
{
    gpio_hold_dis(PIN_AUDIO_PWR);
    gpio_set_level(PIN_AUDIO_PWR, on ? 0 : 1);
    gpio_hold_en(PIN_AUDIO_PWR);
    s_audio_on = on;
}

bool power_audio_is_on(void) { return s_audio_on; }

void power_release_latch(void)
{
    ESP_LOGW(TAG, "releasing battery latch");
    gpio_hold_dis(PIN_VBAT_LATCH);
    gpio_set_level(PIN_VBAT_LATCH, 0);
}

void battery_init(void)
{
    adc_oneshot_unit_init_cfg_t ucfg = { .unit_id = VBAT_ADC_UNIT };
    ESP_ERROR_CHECK(adc_oneshot_new_unit(&ucfg, &s_adc));
    adc_oneshot_chan_cfg_t ccfg = { .atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_12 };
    ESP_ERROR_CHECK(adc_oneshot_config_channel(s_adc, VBAT_ADC_CHAN, &ccfg));
    adc_cali_curve_fitting_config_t cal = {
        .unit_id = VBAT_ADC_UNIT,
        .chan = VBAT_ADC_CHAN,
        .atten = ADC_ATTEN_DB_12,
        .bitwidth = ADC_BITWIDTH_12,
    };
    if (adc_cali_create_scheme_curve_fitting(&cal, &s_cali) != ESP_OK) {
        ESP_LOGW(TAG, "no ADC calibration in eFuse; reading is approximate");
        s_cali = NULL;
    }
}

int battery_mv(void)
{
    if (!s_adc) return -1;
    int sum = 0, n = 0;
    for (int i = 0; i < 16; i++) {
        int raw, mv;
        if (adc_oneshot_read(s_adc, VBAT_ADC_CHAN, &raw) != ESP_OK) continue;
        if (s_cali) {
            adc_cali_raw_to_voltage(s_cali, raw, &mv);
        } else {
            mv = raw * 3100 / 4095;
        }
        sum += mv;
        n++;
    }
    return n ? (sum / n) * 2 : -1;  // 1/2 divider
}

int battery_percent(int mv)
{
    if (mv < 0) return -1;
    if (mv <= 3000) return 0;
    if (mv >= 4120) return 100;
    return (mv - 3000) * 100 / (4120 - 3000);
}

bool power_usb_host_connected(void)
{
    return usb_serial_jtag_is_connected();
}
