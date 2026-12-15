#pragma once
#include <stdbool.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"

typedef enum { BTN_ID_PWR = 0, BTN_ID_BOOT = 1, BTN_ID_BOTH = 2 } btn_id_t;

typedef enum {
    BTN_SHORT,      // largado antes de BTN_LONG_MS
    BTN_LONG,       // emitido ao atingir BTN_LONG_MS (ainda pressionado)
    BTN_VERY_LONG,  // emitido ao atingir BTN_VLONG_MS
} btn_kind_t;

typedef struct {
    btn_id_t id;
    btn_kind_t kind;
} btn_event_t;

// Tempos da gramática dos botões (ms). Ver README.
#define BTN_DEBOUNCE_MS   30
#define BTN_LONG_MS     1500
#define BTN_VLONG_MS    5000
#define BTN_FACTORY_MS 10000  // ambos premidos

// Arranca a leitura (polling a 10 ms) e devolve a fila de eventos.
QueueHandle_t buttons_init(void);
bool buttons_pressed(btn_id_t id);
const char *buttons_describe(const btn_event_t *e);
