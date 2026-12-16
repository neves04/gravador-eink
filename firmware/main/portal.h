#pragma once
// Setup portal: the recorder opens its own Wi-Fi network ("gravador-xxxxxx", password
// shown on screen with a QR code), answers every DNS query with its own address so the
// phone shows the page by itself (captive portal), and serves a form for the home Wi-Fi,
// the server address and the device token. "Guardar e testar" connects to the home
// network and calls the server before the portal closes.
#include <stdbool.h>

typedef enum {
    PORTAL_OFF,
    PORTAL_WAITING,   // form shown, nothing tested yet
    PORTAL_TESTING,
    PORTAL_OK,        // settings saved and the server answered
    PORTAL_FAILED,    // settings saved, but the test failed (see portal_message)
} portal_state_t;

void portal_start(void);
void portal_stop(void);
bool portal_active(void);
portal_state_t portal_state(void);
const char *portal_ssid(void);
const char *portal_password(void);
const char *portal_message(void);  // pt-PT, last test result
