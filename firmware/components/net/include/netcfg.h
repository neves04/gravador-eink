#pragma once
// Network settings stored in NVS (namespace "net"). Set from the serial console
// (phase 7 adds a setup portal). Never logged: secrets are only reported as set/unset.
#include <stdbool.h>
#include "esp_err.h"

typedef struct {
    char ssid[33];
    char pass[65];
    char server[96];  // e.g. http://192.168.1.10:8000 (no trailing slash)
    char token[96];
    char tz[64];      // POSIX time zone from the server, e.g. "WET0WEST,M3.5.0/1,M10.5.0"
    char lang[4];     // on-device language: "en" or "pt"
} netcfg_t;

esp_err_t netcfg_load(netcfg_t *c);
// key: "ssid", "pass", "server", "token", "tz" or "lang". An empty value clears it.
esp_err_t netcfg_set(const char *key, const char *value);
bool netcfg_complete(const netcfg_t *c);
