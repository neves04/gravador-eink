#pragma once
// HTTP calls to the backend (see backend/README.md for the API).
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

// SHA-256 of a file as 64 lowercase hex characters (+ NUL).
esp_err_t sha256_file(const char *path, char hex[65]);

typedef struct {
    int http_status;     // 0 if no HTTP response was received
    char sha256[65];     // checksum the server computed (from the JSON answer)
    int64_t server_time; // UTC epoch from GET /api/v1/status, 0 if unknown
    int server_busy;     // notes the server is still transcribing or summarising
    char tz[64];         // POSIX TZ string of the server's time zone, "" if unknown
    char lang[4];        // language the server wants on the recorders, "" to keep ours
    char fw_version[32]; // firmware published for OTA, "" if none
    char fw_sha256[65];
    int fw_size;
} sync_resp_t;

// What the device tells the server at every sync (shown on the settings page).
typedef struct {
    const char *device_id;
    const char *firmware;
    int battery_mv;
    int rssi;
    int pending;
} sync_report_t;

// GET /api/v1/status: checks the token, reports the device state (report may be NULL)
// and returns the server's clock, time zone and published firmware.
esp_err_t sync_get_status(const char *server, const char *token, const sync_report_t *report,
                          sync_resp_t *out);

// Downloads GET /api/v1/firmware into the other OTA partition, checks size and SHA-256
// and makes it the boot partition (takes effect at the next restart). Aborts (and leaves
// the running firmware untouched) when abort_fn returns true.
esp_err_t sync_ota(const char *server, const char *token, const char *sha_hex, int size,
                   bool (*abort_fn)(void));

// GET /api/v1/tasks: open tasks of the summarised notes, newest first. Writes one line
// per task to 'out' as "text\towner\tdue\n" (owner/due may be empty), with characters
// outside Latin-1 replaced (the display fonts only have Latin-1). *count = tasks written.
esp_err_t sync_get_tasks(const char *server, const char *token, int limit,
                         char *out, size_t out_len, int *count, int *http_status);

// Called between chunks; returning true aborts the upload (e.g. a recording started).
typedef bool (*sync_abort_fn)(void);

// PUT /api/v1/recordings/{id}, streaming the file. Returns ESP_OK when an HTTP answer
// was received (check out->http_status), ESP_ERR_INVALID_STATE if aborted, or a
// transport error.
esp_err_t sync_put_recording(const char *server, const char *token, const char *id,
                             const char *path, const char *sha_hex, int64_t recorded_at,
                             const char *device_id, sync_abort_fn abort_fn, sync_resp_t *out);
