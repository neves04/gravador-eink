// Polls both buttons (esp_timer, 10 ms) with debouncing.
// Polling instead of interrupts: simple, immune to bounce noise, negligible cost.
#include "buttons.h"

#include <stdio.h>
#include "board_pins.h"

#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_timer.h"

#define TICK_MS 10

typedef struct {
    gpio_num_t pin;
    bool raw, stable;
    int raw_ms;        // how long the raw value has been stable
    int held_ms;       // how long it has been held (debounced)
    bool long_sent, vlong_sent;
    bool consumed;     // used by a combo/at boot: no events until released
} btn_t;

static const char *TAG = "btn";
static btn_t s_btn[2] = { { .pin = PIN_BTN_PWR }, { .pin = PIN_BTN_BOOT } };
static QueueHandle_t s_q;
static bool s_combo;
static int s_combo_ms;
static bool s_combo_sent;

static void emit(btn_id_t id, btn_kind_t k)
{
    btn_event_t e = { id, k };
    xQueueSend(s_q, &e, 0);
}

static void tick(void *arg)
{
    for (int i = 0; i < 2; i++) {
        btn_t *b = &s_btn[i];
        bool now = gpio_get_level(b->pin) == 0;
        if (now != b->raw) { b->raw = now; b->raw_ms = 0; }
        else if (b->raw_ms < BTN_DEBOUNCE_MS) b->raw_ms += TICK_MS;
        if (b->raw_ms >= BTN_DEBOUNCE_MS && b->stable != b->raw) {
            b->stable = b->raw;
            if (b->stable) {
                b->held_ms = 0;
                b->long_sent = b->vlong_sent = false;
            } else {
                if (!b->consumed && !b->long_sent && !s_combo) emit((btn_id_t)i, BTN_SHORT);
                else if (!b->consumed && b->long_sent && !b->vlong_sent && !s_combo) emit((btn_id_t)i, BTN_LONG_UP);
                b->consumed = false;
            }
        }
    }

    bool both = s_btn[0].stable && s_btn[1].stable;
    if (both && !s_combo) {
        s_combo = true;
        s_combo_ms = 0;
        s_combo_sent = false;
        s_btn[0].consumed = s_btn[1].consumed = true;
    }
    if (s_combo) {
        if (both) {
            s_combo_ms += TICK_MS;
            if (!s_combo_sent && s_combo_ms >= BTN_FACTORY_MS) {
                s_combo_sent = true;
                emit(BTN_ID_BOTH, BTN_VERY_LONG);
            }
        } else if (!s_btn[0].stable && !s_btn[1].stable) {
            s_combo = false;
        }
        return;
    }

    for (int i = 0; i < 2; i++) {
        btn_t *b = &s_btn[i];
        if (!b->stable || b->consumed) continue;
        b->held_ms += TICK_MS;
        if (!b->long_sent && b->held_ms >= BTN_LONG_MS) { b->long_sent = true; emit((btn_id_t)i, BTN_LONG); }
        if (!b->vlong_sent && b->held_ms >= BTN_VLONG_MS) { b->vlong_sent = true; emit((btn_id_t)i, BTN_VERY_LONG); }
    }
}

QueueHandle_t buttons_init(void)
{
    if (s_q) return s_q;
    s_q = xQueueCreate(8, sizeof(btn_event_t));
    gpio_config_t c = {
        .pin_bit_mask = (1ULL << PIN_BTN_PWR) | (1ULL << PIN_BTN_BOOT),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&c);
    // A button already held at boot (e.g. PWR to power on/wake) is ignored until released.
    for (int i = 0; i < 2; i++) {
        btn_t *b = &s_btn[i];
        b->raw = b->stable = gpio_get_level(b->pin) == 0;
        b->raw_ms = BTN_DEBOUNCE_MS;
        b->consumed = b->stable;
    }
    const esp_timer_create_args_t args = { .callback = tick, .name = "btn" };
    esp_timer_handle_t t;
    ESP_ERROR_CHECK(esp_timer_create(&args, &t));
    ESP_ERROR_CHECK(esp_timer_start_periodic(t, TICK_MS * 1000));
    ESP_LOGI(TAG, "buttons ready (PWR=GPIO%d, BOOT=GPIO%d)", PIN_BTN_PWR, PIN_BTN_BOOT);
    return s_q;
}

bool buttons_pressed(btn_id_t id)
{
    if (id == BTN_ID_BOTH) return s_btn[0].stable && s_btn[1].stable;
    return s_btn[id].stable;
}

const char *buttons_describe(const btn_event_t *e)
{
    static const char *names[] = { "PWR", "BOOT", "PWR+BOOT" };
    static const char *kinds[] = { "short", "long", "very long", "long, released" };
    static char buf[32];
    snprintf(buf, sizeof(buf), "%s %s", names[e->id], kinds[e->kind]);
    return buf;
}
