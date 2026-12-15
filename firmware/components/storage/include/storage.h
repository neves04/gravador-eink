#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

// Two possible places for recordings:
//  - microSD (SDMMC 1-bit) at /sdcard/rec, preferred when present;
//  - internal FAT partition "storage" (~2.8 MB, ~90 s) at /flash/rec, always available.
// Recordings already on flash stay there until uploaded, even after a card
// appears; only new ones go to the card.
#define STORAGE_SD_ROOT    "/sdcard/rec"
#define STORAGE_FLASH_ROOT "/flash/rec"

esp_err_t storage_init(void);   // mounts flash and tries the card
bool storage_has_sd(void);
// Tries to mount the card if not mounted yet. Returns true if the state changed.
// Blocks up to ~1 s without a card: never call it from the audio path.
bool storage_poll_sd(void);
// Marks the card as lost (e.g. write error) and unmounts it.
void storage_sd_lost(void);
// Directory for new recordings.
const char *storage_active_root(void);
// Free bytes on the filesystem that holds 'root'.
uint64_t storage_free_bytes(const char *root);
