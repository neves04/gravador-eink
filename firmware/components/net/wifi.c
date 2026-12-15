#include "wifi.h"

#include <stdio.h>
#include <string.h>
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"

static const char *TAG = "wifi";
#define BIT_UP    BIT0
#define BIT_FAIL  BIT1

static EventGroupHandle_t s_ev;
static bool s_inited, s_started;
static volatile uint8_t s_reason;

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        s_reason = ((wifi_event_sta_disconnected_t *)data)->reason;
        xEventGroupClearBits(s_ev, BIT_UP);
        xEventGroupSetBits(s_ev, BIT_FAIL);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(s_ev, BIT_UP);
    }
}

static esp_err_t init_once(void)
{
    if (s_inited) return ESP_OK;
    s_ev = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    esp_err_t err = esp_event_loop_create_default();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) return err;
    esp_netif_t *netif = esp_netif_create_default_wifi_sta();
    esp_netif_set_hostname(netif, wifi_device_id());
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));  // credentials live in our own NVS keys
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, on_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    s_inited = true;
    return ESP_OK;
}

esp_err_t wifi_up(const char *ssid, const char *pass, int timeout_ms)
{
    if (wifi_is_up()) return ESP_OK;
    esp_err_t err = init_once();
    if (err != ESP_OK) return err;
    wifi_config_t wc = { 0 };
    snprintf((char *)wc.sta.ssid, sizeof(wc.sta.ssid), "%s", ssid);
    snprintf((char *)wc.sta.password, sizeof(wc.sta.password), "%s", pass);
    wc.sta.threshold.authmode = pass[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    wc.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    if (!s_started) {
        ESP_ERROR_CHECK(esp_wifi_start());
        s_started = true;
    }

    // A few attempts: an association right after a previous disconnect is sometimes
    // rejected by the AP with an auth error, so only a repeated failure counts.
    TickType_t end = xTaskGetTickCount() + pdMS_TO_TICKS(timeout_ms);
    int auth_failures = 0;
    for (int attempt = 0; attempt < 3; attempt++) {
        xEventGroupClearBits(s_ev, BIT_UP | BIT_FAIL);
        s_reason = 0;
        esp_wifi_connect();
        TickType_t now = xTaskGetTickCount();
        if (now >= end) break;
        EventBits_t b = xEventGroupWaitBits(s_ev, BIT_UP | BIT_FAIL, pdFALSE, pdFALSE, end - now);
        if (b & BIT_UP) {
            ESP_LOGI(TAG, "connected, RSSI %d dBm", wifi_rssi());
            return ESP_OK;
        }
        if (!(b & BIT_FAIL)) break;  // timed out
        ESP_LOGW(TAG, "connect failed (reason %d)", s_reason);
        if (s_reason == WIFI_REASON_NO_AP_FOUND) { wifi_down(); return ESP_ERR_NOT_FOUND; }
        if (s_reason == WIFI_REASON_AUTH_FAIL || s_reason == WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT ||
            s_reason == WIFI_REASON_HANDSHAKE_TIMEOUT) {
            auth_failures++;
        }
        vTaskDelay(pdMS_TO_TICKS(1000 + 1000 * attempt));
    }
    wifi_down();
    return auth_failures >= 2 ? ESP_ERR_INVALID_RESPONSE : ESP_ERR_TIMEOUT;
}

void wifi_down(void)
{
    if (!s_started) return;
    esp_wifi_disconnect();
    esp_wifi_stop();
    s_started = false;
    xEventGroupClearBits(s_ev, BIT_UP);
    ESP_LOGI(TAG, "off");
}

bool wifi_is_up(void)
{
    return s_inited && (xEventGroupGetBits(s_ev) & BIT_UP);
}

int wifi_rssi(void)
{
    wifi_ap_record_t ap;
    return (wifi_is_up() && esp_wifi_sta_get_ap_info(&ap) == ESP_OK) ? ap.rssi : 0;
}

const char *wifi_device_id(void)
{
    static char id[20];
    if (!id[0]) {
        uint8_t mac[6];
        esp_read_mac(mac, ESP_MAC_WIFI_STA);
        snprintf(id, sizeof(id), "gravador-%02x%02x%02x", mac[3], mac[4], mac[5]);
    }
    return id;
}
