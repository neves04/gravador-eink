// On-device language (screen and setup page). English is the default; the setup page
// and the server (settings page, "Recorder language") can switch it. Saved in NVS.
#pragma once
#include <stdbool.h>

typedef enum { LANG_EN = 0, LANG_PT = 1 } lang_t;

extern volatile lang_t g_lang;

// L("English", "Português"): picks the text for the current language. Both versions
// stay next to each other in the code. Screen fonts are Latin-1: no "…" or curly quotes.
#define L(en, pt) (g_lang == LANG_PT ? (pt) : (en))

void lang_init(void);               // loads the saved language
bool lang_set(const char *code);    // "en" or "pt": saves it and redraws; true if it changed
const char *lang_code(void);        // "en" or "pt"
