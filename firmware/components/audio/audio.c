// ES8311 via esp_codec_dev (Espressif, Apache-2.0). Dois objetos de codec sobre o
// mesmo chip: um só ADC (gravar, amplificador desligado) e um só DAC (tocar).
// Cada sessão abre o chip do zero no modo certo, por isso nunca se misturam.
#include "audio.h"
#include "board_i2c.h"
#include "board_pins.h"
#include "board_power.h"

#include "driver/gpio.h"
#include "driver/i2s_std.h"
#include "esp_codec_dev.h"
#include "esp_codec_dev_defaults.h"
#include "esp_check.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "audio";

static i2s_chan_handle_t s_tx, s_rx;
static esp_codec_dev_handle_t s_rec, s_play;
static esp_codec_dev_handle_t s_active;
static int16_t s_stereo[AUDIO_CHUNK * 2];
static float s_gain = AUDIO_MIC_GAIN_DB_DEFAULT;
static int s_volume = AUDIO_VOLUME_DEFAULT;

static esp_err_t i2s_setup(void)
{
    i2s_chan_config_t chan = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    // 16 x 30 ms = ~0,5 s em DMA: cobre as pausas de cache durante escritas na flash
    // interna (apagar um setor pode levar centenas de ms), com a ISR em IRAM.
    chan.dma_desc_num = 16;
    chan.dma_frame_num = 480;
    chan.auto_clear = true;         // toca silêncio se faltarem dados
    ESP_RETURN_ON_ERROR(i2s_new_channel(&chan, &s_tx, &s_rx), TAG, "i2s_new_channel");

    i2s_std_config_t std = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_RATE),  // MCLK = 256 x fs
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = PIN_I2S_MCLK,
            .bclk = PIN_I2S_BCLK,
            .ws = PIN_I2S_LRCK,
            .dout = PIN_I2S_DOUT,
            .din = PIN_I2S_DIN,
        },
    };
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(s_tx, &std), TAG, "tx std");
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(s_rx, &std), TAG, "rx std");
    return ESP_OK;
}

esp_err_t audio_init(void)
{
    if (s_rec) return ESP_OK;
    // Amplificador desligado até haver reprodução.
    gpio_set_level(PIN_PA_EN, 0);
    gpio_config_t pa = { .pin_bit_mask = 1ULL << PIN_PA_EN, .mode = GPIO_MODE_OUTPUT };
    gpio_config(&pa);

    ESP_RETURN_ON_ERROR(i2s_setup(), TAG, "i2s");

    audio_codec_i2s_cfg_t i2s_cfg = { .port = I2S_NUM_0, .rx_handle = s_rx, .tx_handle = s_tx };
    const audio_codec_data_if_t *data_if = audio_codec_new_i2s_data(&i2s_cfg);
    audio_codec_i2c_cfg_t i2c_cfg = {
        .port = I2C_NUM_0,
        .addr = ES8311_CODEC_DEFAULT_ADDR,  // 0x30 em 8 bits = 0x18 em 7 bits
        .bus_handle = board_i2c_bus(),
    };
    const audio_codec_ctrl_if_t *ctrl_if = audio_codec_new_i2c_ctrl(&i2c_cfg);
    const audio_codec_gpio_if_t *gpio_if = audio_codec_new_gpio();
    if (!data_if || !ctrl_if || !gpio_if) return ESP_FAIL;

    es8311_codec_cfg_t adc = {
        .ctrl_if = ctrl_if,
        .gpio_if = gpio_if,
        .codec_mode = ESP_CODEC_DEV_WORK_MODE_ADC,
        .pa_pin = -1,
        .use_mclk = true,
        .no_dac_ref = true,  // canal direito vazio em vez de eco do DAC
    };
    es8311_codec_cfg_t dac = {
        .ctrl_if = ctrl_if,
        .gpio_if = gpio_if,
        .codec_mode = ESP_CODEC_DEV_WORK_MODE_DAC,
        .pa_pin = PIN_PA_EN,
        .pa_reverted = false,  // PA ativo HIGH (board_cfg.txt oficial, sem 'reverted')
        .use_mclk = true,
        .hw_gain = { .pa_voltage = 5.0, .codec_dac_voltage = 3.3 },
    };
    const audio_codec_if_t *adc_if = es8311_codec_new(&adc);
    const audio_codec_if_t *dac_if = es8311_codec_new(&dac);
    if (!adc_if || !dac_if) return ESP_FAIL;

    esp_codec_dev_cfg_t rec = { .dev_type = ESP_CODEC_DEV_TYPE_IN, .codec_if = adc_if, .data_if = data_if };
    esp_codec_dev_cfg_t play = { .dev_type = ESP_CODEC_DEV_TYPE_OUT, .codec_if = dac_if, .data_if = data_if };
    s_rec = esp_codec_dev_new(&rec);
    s_play = esp_codec_dev_new(&play);
    if (!s_rec || !s_play) return ESP_FAIL;
    ESP_LOGI(TAG, "pronto (ganho %.0f dB, volume %d)", s_gain, s_volume);
    return ESP_OK;
}

static esp_err_t open_dev(esp_codec_dev_handle_t dev)
{
    if (s_active) return ESP_ERR_INVALID_STATE;
    power_audio(true);
    vTaskDelay(pdMS_TO_TICKS(30));  // estabilizar o rail antes de configurar o chip
    esp_codec_dev_sample_info_t fs = {
        .sample_rate = AUDIO_RATE,
        .channel = 2,
        .bits_per_sample = 16,
    };
    // O esp_codec_dev desativa o canal antes de o reconfigurar; na primeira vez o
    // canal ainda não está ativo e o driver I2S regista um erro inofensivo.
    esp_log_level_set("i2s_common", ESP_LOG_NONE);
    int rc = esp_codec_dev_open(dev, &fs);
    esp_log_level_set("i2s_common", ESP_LOG_WARN);
    if (rc != ESP_CODEC_DEV_OK) {
        power_audio(false);
        return ESP_FAIL;
    }
    s_active = dev;
    return ESP_OK;
}

static void close_dev(void)
{
    if (!s_active) return;
    esp_codec_dev_close(s_active);
    s_active = NULL;
    gpio_set_level(PIN_PA_EN, 0);
    power_audio(false);
}

esp_err_t audio_rec_start(void)
{
    ESP_RETURN_ON_ERROR(open_dev(s_rec), TAG, "abrir gravação");
    esp_codec_dev_set_in_gain(s_rec, s_gain);
    // Descarta ~100 ms: o ADC arranca com um transitório.
    for (int i = 0; i < 5; i++) esp_codec_dev_read(s_rec, s_stereo, sizeof(s_stereo));
    return ESP_OK;
}

esp_err_t audio_rec_read(int16_t *mono, size_t frames)
{
    while (frames) {
        size_t n = frames > AUDIO_CHUNK ? AUDIO_CHUNK : frames;
        if (esp_codec_dev_read(s_rec, s_stereo, n * 4) != ESP_CODEC_DEV_OK) return ESP_FAIL;
        for (size_t i = 0; i < n; i++) mono[i] = s_stereo[2 * i];  // microfone no canal esquerdo
        mono += n;
        frames -= n;
    }
    return ESP_OK;
}

void audio_rec_stop(void) { close_dev(); }

esp_err_t audio_play_start(void)
{
    ESP_RETURN_ON_ERROR(open_dev(s_play), TAG, "abrir reprodução");
    esp_codec_dev_set_out_vol(s_play, s_volume);
    return ESP_OK;
}

esp_err_t audio_play_write(const int16_t *mono, size_t frames)
{
    while (frames) {
        size_t n = frames > AUDIO_CHUNK ? AUDIO_CHUNK : frames;
        for (size_t i = 0; i < n; i++) s_stereo[2 * i] = s_stereo[2 * i + 1] = mono[i];
        if (esp_codec_dev_write(s_play, s_stereo, n * 4) != ESP_CODEC_DEV_OK) return ESP_FAIL;
        mono += n;
        frames -= n;
    }
    return ESP_OK;
}

void audio_play_stop(void) { close_dev(); }

void audio_set_mic_gain(float db)
{
    s_gain = db;
    if (s_active == s_rec) esp_codec_dev_set_in_gain(s_rec, db);
}

float audio_mic_gain(void) { return s_gain; }

void audio_set_volume(int vol)
{
    s_volume = vol < 0 ? 0 : vol > 100 ? 100 : vol;
    if (s_active == s_play) esp_codec_dev_set_out_vol(s_play, s_volume);
}

int audio_volume(void) { return s_volume; }
