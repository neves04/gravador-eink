#include "lang.h"
#include "app.h"
#include "netcfg.h"

#include <string.h>
#include "esp_log.h"

volatile lang_t g_lang = LANG_EN;

void lang_init(void)
{
    netcfg_t c;
    if (netcfg_load(&c) == ESP_OK && !strcmp(c.lang, "pt")) g_lang = LANG_PT;
}

const char *lang_code(void) { return g_lang == LANG_PT ? "pt" : "en"; }

bool lang_set(const char *code)
{
    lang_t l;
    if (!strcmp(code, "pt")) l = LANG_PT;
    else if (!strcmp(code, "en")) l = LANG_EN;
    else return false;
    if (l == g_lang) return false;
    g_lang = l;
    netcfg_set("lang", code);
    ESP_LOGI("lang", "language: %s", code);
    g_app.redraw = true;
    return true;
}
