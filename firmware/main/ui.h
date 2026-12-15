#pragma once
#include <stdbool.h>

typedef enum { SCREEN_HOME, SCREEN_TASKS, SCREEN_HELP, SCREEN_COUNT } screen_t;

// Desenha o ecrã correspondente ao estado atual e faz refresh (parcial, com
// refresh completo periódico ou ao mudar de "modo").
void ui_render(screen_t screen);
// Mensagem curta mostrada no ecrã inicial durante alguns segundos.
void ui_flash_message(const char *msg);
// Ecrã final antes de dormir.
void ui_sleep_screen(void);
