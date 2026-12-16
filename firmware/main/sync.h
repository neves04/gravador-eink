#pragma once
// Background upload of pending recordings. Recording always has priority: an upload
// in progress is aborted when a recording starts and resumes later from scratch.
#include <stdbool.h>
#include <stdint.h>

typedef enum {
    SYNC_OFF,          // not configured, or idle with Wi-Fi off
    SYNC_CONNECTING,
    SYNC_ONLINE,       // Wi-Fi up, talking to the server
    SYNC_ERROR,        // last attempt failed (see sync_last_error)
} sync_state_t;

void sync_start(void);
// Asks for a sync as soon as possible (after a recording, BOOT long, console).
// force: also connect when nothing is pending (checks the server and the clock).
void sync_kick(bool force);
// Stops any upload and turns Wi-Fi off (before deep sleep).
void sync_stop(void);
// Re-reads the network settings after they changed on the console.
void sync_reload_config(void);
// Pauses syncing while the setup portal owns the Wi-Fi (aborts a run in progress).
void sync_hold(bool on);
// Confirms a firmware installed by OTA so the bootloader keeps it (see sync.c).
void sync_confirm_firmware(const char *why);

sync_state_t sync_state(void);
bool sync_configured(void);
// Short pt-PT text for the screen, e.g. "Sem Wi-Fi", or NULL.
const char *sync_last_error(void);
int64_t sync_last_ok(void);   // UTC epoch of the last successful contact, 0 if never
int sync_uploading(void);
int sync_runs(void);          // sync attempts finished since boot     // notes left in the current run, 0 if not uploading

// Open tasks fetched from the server at the last sync, cached on flash so they
// survive sleep and reboots. Lines of "text\towner\tdue". NULL if none fetched yet.
#define SYNC_TASKS_FILE "/flash/tasks.txt"
