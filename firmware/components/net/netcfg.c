#include "netcfg.h"

#include <string.h>
#include "nvs.h"

#define NS "net"

static void get_str(nvs_handle_t h, const char *key, char *out, size_t len)
{
    size_t n = len;
    if (nvs_get_str(h, key, out, &n) != ESP_OK) out[0] = 0;
}

esp_err_t netcfg_load(netcfg_t *c)
{
    memset(c, 0, sizeof(*c));
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READONLY, &h);
    if (err == ESP_ERR_NVS_NOT_FOUND) return ESP_OK;  // nothing configured yet
    if (err != ESP_OK) return err;
    get_str(h, "ssid", c->ssid, sizeof(c->ssid));
    get_str(h, "pass", c->pass, sizeof(c->pass));
    get_str(h, "server", c->server, sizeof(c->server));
    get_str(h, "token", c->token, sizeof(c->token));
    get_str(h, "tz", c->tz, sizeof(c->tz));
    get_str(h, "lang", c->lang, sizeof(c->lang));
    nvs_close(h);
    size_t n = strlen(c->server);
    while (n && c->server[n - 1] == '/') c->server[--n] = 0;
    return ESP_OK;
}

esp_err_t netcfg_set(const char *key, const char *value)
{
    static const struct { const char *key; size_t max; } keys[] = {
        { "ssid", sizeof(((netcfg_t *)0)->ssid) },
        { "pass", sizeof(((netcfg_t *)0)->pass) },
        { "server", sizeof(((netcfg_t *)0)->server) },
        { "token", sizeof(((netcfg_t *)0)->token) },
        { "tz", sizeof(((netcfg_t *)0)->tz) },
        { "lang", sizeof(((netcfg_t *)0)->lang) },
    };
    size_t max = 0;
    for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); i++) {
        if (!strcmp(key, keys[i].key)) max = keys[i].max;
    }
    if (!max) return ESP_ERR_INVALID_ARG;
    if (strlen(value) >= max) return ESP_ERR_INVALID_SIZE;

    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    err = value[0] ? nvs_set_str(h, key, value) : nvs_erase_key(h, key);
    if (err == ESP_ERR_NVS_NOT_FOUND) err = ESP_OK;
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

bool netcfg_complete(const netcfg_t *c)
{
    return c->ssid[0] && c->server[0] && c->token[0];
}
