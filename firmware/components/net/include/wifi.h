#pragma once
// Wi-Fi station, brought up only while syncing (it costs power and RF can couple
// into the microphone), and torn down afterwards.
#include <stdbool.h>
#include "esp_err.h"

// Connects and waits for an IP address. ESP_ERR_TIMEOUT if not connected in time,
// ESP_ERR_NOT_FOUND if the network was not seen, ESP_ERR_INVALID_RESPONSE on bad password.
esp_err_t wifi_up(const char *ssid, const char *pass, int timeout_ms);
void wifi_down(void);
bool wifi_is_up(void);
int wifi_rssi(void);  // dBm, 0 if not connected
// Access point for the setup portal (Wi-Fi AP + station at the same time, so the
// home network can be tested while the phone stays connected). 192.168.4.1.
esp_err_t wifi_ap_start(const char *ssid, const char *pass);
void wifi_ap_stop(void);

typedef struct {
    char ssid[33];
    int rssi;
    bool open;
} wifi_net_t;
// Scans for networks (needs the AP or station started). Strongest first, no duplicates.
int wifi_scan(wifi_net_t *out, int max);

// Stable device name from the MAC address, e.g. "gravador-1a2b3c".
const char *wifi_device_id(void);
