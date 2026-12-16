#pragma once
#include <stdbool.h>

typedef enum { SCREEN_HOME, SCREEN_TASKS, SCREEN_HELP, SCREEN_COUNT } screen_t;

// Draws the screen for the current state and refreshes it (partial, with a
// periodic full refresh or when switching "mode").
void ui_render(screen_t screen);
// Short message shown on the home screen for a few seconds.
void ui_flash_message(const char *msg);
// Final screen before sleep.
void ui_sleep_screen(const char *why);  // why: NULL for the plain "A dormir"
