#pragma once
#include <stdbool.h>
#include <time.h>
#include "esp_err.h"

// The RTC always stores UTC; conversion to local time uses the system TZ.
esp_err_t pcf85063_init(void);
// Reads the time (UTC). 'valid' is false if the oscillator stopped (power loss).
esp_err_t pcf85063_read(struct tm *utc, bool *valid);
esp_err_t pcf85063_write(const struct tm *utc);
// Copies the RTC time to the system clock if it is valid.
bool pcf85063_to_system(void);
// Result of the last pcf85063_to_system() call, for diagnostics.
const char *pcf85063_boot_status(void);
