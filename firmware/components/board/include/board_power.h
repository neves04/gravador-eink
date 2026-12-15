#pragma once
#include <stdbool.h>
#include <stdint.h>

// Call first thing at boot: holds the battery latch, turns the codec rail on
// (required for a clean I2C bus, see board_power.c) and leaves the panel rail off.
// Wait ~30 ms afterwards before using I2C.
void power_init(void);

void power_epd(bool on);
void power_audio(bool on);
bool power_audio_is_on(void);

// Releases the battery latch. Only powers off when running on battery;
// with USB connected the board stays powered.
void power_release_latch(void);

void battery_init(void);
// Battery voltage in mV (average of several readings), or -1 on error.
int battery_mv(void);
// Approximate percentage (linear 3.0–4.12 V, as in the official example).
int battery_percent(int mv);

// true if a USB host is talking to the USB-Serial-JTAG (PC connected).
// A plain charger is not detected: only use this for logs/soft decisions.
bool power_usb_host_connected(void);
