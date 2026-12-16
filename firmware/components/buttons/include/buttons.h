#pragma once
#include <stdbool.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"

typedef enum { BTN_ID_PWR = 0, BTN_ID_BOOT = 1, BTN_ID_BOTH = 2 } btn_id_t;

typedef enum {
    BTN_SHORT,      // released before BTN_LONG_MS
    BTN_LONG,       // emitted when BTN_LONG_MS is reached (still held)
    BTN_VERY_LONG,  // emitted when BTN_VLONG_MS is reached
    BTN_LONG_UP,    // released after BTN_LONG but before BTN_VERY_LONG
} btn_kind_t;

typedef struct {
    btn_id_t id;
    btn_kind_t kind;
} btn_event_t;

// Button gesture timings (ms). See README.
#define BTN_DEBOUNCE_MS   30
#define BTN_LONG_MS     1500
#define BTN_VLONG_MS    5000
#define BTN_FACTORY_MS 10000  // both held

// Starts polling (every 10 ms) and returns the event queue.
QueueHandle_t buttons_init(void);
bool buttons_pressed(btn_id_t id);
const char *buttons_describe(const btn_event_t *e);
