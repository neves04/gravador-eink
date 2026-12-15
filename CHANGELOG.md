# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/) (pre-1.0: minor = project phase).

## [Unreleased]

## [0.5.0] - 2026-12-15

Phase 5: device ↔ server sync.

### Added
- Wi-Fi station brought up only for uploads; settings in NVS, set from the console
  (`wifi`, `server`, `token`, `net`, `sync`).
- Automatic upload of pending notes (oldest first, streamed, SHA-256): the audio is
  deleted only when the server echoes the same checksum; failures back off from 15 s to
  15 min; a recording pauses any upload in progress; BOOT long syncs now.
- Device clock set from the backend (no internet needed), also right after a boot
  without a valid time.
- Screen shows the real Wi-Fi state, upload progress and the last sync error.

### Fixed
- `wifi` console command no longer triggers a connection before the password is saved.

## [0.4.0] - 2026-12-15

Phase 4: minimal backend.

### Added
- Backend (FastAPI + SQLite, slim Docker image, no models or GPU inside).
- Streamed upload `PUT /api/v1/recordings/{id}` with shared token and SHA-256: stored
  only when the checksum matches, idempotent retries, `409` for a reused id with
  different audio, cut-off uploads leave nothing behind.
- Transcription through an external Whisper server (Wyoming protocol over TCP), one note
  at a time; failures retried with backoff (1 min up to hourly), never dropped; notes
  interrupted by a restart are requeued.
- Read-only web page, audio download, retry and status endpoints.
- Device simulator (`backend/tools/simulate_device.py`) and tests with a fake Wyoming
  server.

## [0.3.0] - 2026-12-15

Phases 1–3: firmware bring-up, audio and persistent recording.

### Added
- Board bring-up for the Waveshare ESP32-S3-ePaper-1.54 V2: power rails, I2C, PCF85063
  RTC, SHTC3, battery ADC, buttons (short/long/very long/combo), deep sleep.
- SSD1681 e-paper driver using the panel's OTP waveforms, with partial refresh; DejaVu
  bitmap fonts with Portuguese accents.
- ES8311 audio through `esp_codec_dev`: 16 kHz mono recording and playback.
- Persistent recording to microSD or internal flash with a PSRAM ring buffer, streaming
  WAV writer (header synced every 2 s), atomic metadata and crash/power-loss recovery.
- Persistent upload queue (`recording` → `pending` → `sent` → `confirmed`).
- E-ink UI (home, tasks, help, recording screens) and serial console
  (`rec`, `stop`, `play`, `list`, `del`, `time`, `wav`, ...).
- `tools/wav_dump.py`: lossless copy of the latest recording over USB.

### Fixed
- I2C bus disturbed and RTC oscillator-stop flag set after a chip reset: the codec
  power rail is now kept on and latched (see `docs/hardware.md`).

[Unreleased]: ../../compare/v0.5.0...HEAD
[0.5.0]: ../../compare/v0.4.0...v0.5.0
[0.4.0]: ../../compare/v0.3.0...v0.4.0
[0.3.0]: ../../src/tag/v0.3.0
