#pragma once
// Persistent recording queue. Each recording has two files in the same folder:
//   <id>.wav   the audio
//   <id>.meta  state as "key=value" text (written atomically)
// IDs are unique: YYYYMMDD-HHMMSS-NNNN (UTC time from the RTC + persistent NVS counter).
// A recording is only deleted after the backend confirms receipt with a checksum (phase 5).
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

typedef enum {
    REC_RECORDING = 0,  // being written (or interrupted by a crash/power loss)
    REC_PENDING,        // closed, waiting for upload
    REC_SENT,           // uploaded, waiting for confirmation
    REC_CONFIRMED,      // confirmed by the backend: may be deleted when space runs out
} rec_state_t;

typedef struct {
    char id[32];
    char dir[16];        // "/sdcard/rec" or "/flash/rec"
    rec_state_t state;
    uint32_t bytes;      // audio bytes (excluding header)
    int64_t started;     // UTC epoch (0 if the time was unknown)
    uint32_t dur_ms;
    int attempts;        // failed upload attempts
    uint32_t seq;        // global counter (creation order, independent of the clock)
} rec_meta_t;

// Boot-time recovery: REC_RECORDING entries become REC_PENDING with a fixed
// WAV header; WAV files without a .meta get one.
esp_err_t recq_init(void);
// Creates a new recording (state REC_RECORDING) in the given directory.
esp_err_t recq_create(const char *dir, int64_t started_utc, rec_meta_t *out);
esp_err_t recq_save(const rec_meta_t *m);
// Oldest recording not yet confirmed by the backend (PENDING or SENT). false if none.
bool recq_oldest_pending(rec_meta_t *out);
// The backend confirmed the upload: marks it CONFIRMED and deletes the audio. The small
// .meta of the last few confirmed notes is kept for the home screen.
esp_err_t recq_confirm(rec_meta_t *m);
// Deletes a recording (WAV + meta).
esp_err_t recq_delete(const rec_meta_t *m);
void recq_wav_path(const rec_meta_t *m, char *buf, size_t len);
// Number of recordings not yet confirmed (PENDING + SENT), across all directories.
int recq_pending_count(void);
// Iterates over all recordings; return false from the callback to stop.
void recq_foreach(bool (*cb)(const rec_meta_t *m, void *arg), void *arg);
// Most recently created recording. with_audio skips confirmed ones (audio deleted).
bool recq_latest(rec_meta_t *out, bool with_audio);
const char *recq_state_name(rec_state_t s);
