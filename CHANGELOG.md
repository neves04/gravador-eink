# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/) (pre-1.0: minor = project phase).

## [Unreleased]

### Added

- Notes from files: the dashboard's *Upload* page takes audio and video files (voice
  messages, calls or meetings recorded on a phone or computer, videos). The server keeps
  only the sound, converted with ffmpeg to the recorder's format, and the note goes
  through the same Whisper and Ollama queue. The date comes from the file's metadata
  (or its modification time), the same file uploaded twice opens the existing note, and
  the file name is shown on the note and given to the model as context.
- `MAX_MEDIA_UPLOAD_MB` (default 4096) and `MEDIA_TIMEOUT_S` (default 1800).
- Markdown files edited, moved or deleted outside the server (by Obsidian or a notes app
  reading the same folder) are left alone: the server no longer overwrites or deletes
  them. The note page says when its file was changed elsewhere.

### Changed

- The backend image includes ffmpeg (from Debian), which makes it about 450 MB larger.
  ffmpeg only reads local files of a fixed list of audio and video formats: playlists
  that could make it open other files or URLs are refused.

### Fixed

- The note page's *Markdown* button returned the note page instead of the file (the
  `/notes/{id}.md` route was shadowed by `/notes/{id}`).

## [0.7.0] - 2026-12-16

Phase 7: easy setup, OTA, power management.

### Added
- Backend first-run page (one-time code from the log) and settings page: Whisper, Ollama
  (model list from the server), time zone, device token, recorders seen, firmware
  upload, dashboard password. Connection tests for Whisper and Ollama. No `.env` needed;
  values in an existing `.env` become initial values that the settings page can change.
- Device token generated on first start; it can be renewed from the settings page.
- Recorder setup page: BOOT 5 s opens its own Wi-Fi network with a QR code on screen and
  a captive page to pick the Wi-Fi and enter server and token, then tests both and shows
  the result.
- PWR+BOOT 10 s forgets the network settings (never the recordings) and opens the setup.
- Each sync reports battery, signal, firmware and pending notes to the server, and takes
  the server's time zone.
- OTA updates from the settings page: SHA-256 checked, only when idle with nothing to
  upload and enough battery, automatic rollback if the new firmware does not reach the
  server (or crashes) within 30 minutes.
- Power: a recording is closed properly below 3.35 V, none starts below 3.45 V, the
  recorder sleeps after 10 idle minutes on battery and wakes every 30 minutes to retry
  pending uploads quietly.
- Languages: English and European Portuguese for the dashboard (default: the browser's),
  the recorder (screen and setup page, switch on the page or from the server) and the
  summaries and Markdown files (default: the spoken language). English prompts for the
  model.
- `firmware/tools/release.sh` builds the full flash image and the OTA image.
- README: step-by-step install guide.

### Changed
- `.env` is optional and `.env.example` lists only overrides.
- The time zone is no longer fixed to Lisbon on the device.
- English is the default language of a new recorder; existing ones switch with the
  setup page, `lang pt` on the console or *Recorder language* on the settings page.

## [0.6.0] - 2026-12-16

Phase 6: summaries, Markdown export, dashboard.

### Added
- Backend: Ollama step after transcription (JSON Schema output validated with Pydantic,
  one retry): title, kind (note, meeting, call…), summary, participants, key points,
  decisions, tasks with owner and due date, open questions, tags.
- Long transcripts (meetings over ~45 min) summarised in parts and merged.
- Speakers and task owners deduced from the content, marked as probable; names that do
  not occur in the transcript are dropped.
- Markdown export, one file per note (`data/notes/YYYY/MM/`), with front matter.
- Dashboard with its own password (`DASHBOARD_PASSWORD`): search, filters, note page
  with audio, tasks page, redo transcript/summary, delete.
- API: `DELETE /api/v1/recordings/{id}`, `GET /api/v1/tasks`,
  `POST /api/v1/tasks/{id}/done`, `retry?stage=summary`.
- Device: tasks screen with the open tasks, fetched at each sync and kept on flash.
- Simulator `--wait` prints the summary and tasks.

### Known issues
- Whisper can hallucinate a sentence on a recording with no speech, which then gets a
  made-up title.
- Deduced speakers and task owners are sometimes wrong (always marked as probable).

### Changed
- New settings: `DASHBOARD_PASSWORD`, `TIMEZONE`, `NOTES_DIR`, `OLLAMA_TIMEOUT_S`.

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

[Unreleased]: ../../compare/v0.7.0...HEAD
[0.7.0]: ../../compare/v0.6.0...v0.7.0
[0.6.0]: ../../compare/v0.5.0...v0.6.0
[0.5.0]: ../../compare/v0.4.0...v0.5.0
[0.4.0]: ../../compare/v0.3.0...v0.4.0
[0.3.0]: ../../src/tag/v0.3.0
