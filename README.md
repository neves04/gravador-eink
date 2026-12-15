# gravador-eink

A pocket voice-note recorder with an e-ink screen and **100% local AI**.

Press a button, talk, press again to stop. The device stores the audio and, whenever
Wi-Fi is available, uploads it to a server on your own network. The server transcribes it
with a [Whisper](https://github.com/openai/whisper) server speaking the
[Wyoming protocol](https://github.com/OHF-Voice/wyoming) and generates a title, summary,
decisions, action items and tags with an [Ollama](https://ollama.com) server, also for
meetings and calls (long recordings are summarised in parts). Both run on your own
network; the backend only connects to them. The device screen shows
status, the latest note and pending tasks.

No cloud, no API keys, no telemetry. Audio never leaves your network.

> **Status:** work in progress, built in phases. Recording, upload, transcription,
> summaries, Markdown export and the dashboard work; power management, a Wi-Fi setup
> portal and OTA updates come next. See [Status](#status).
>
> The device UI is in European Portuguese (pt-PT); code and docs are in English.

```
┌──────────────── ESP32-S3 (firmware/) ────────────────┐        ┌────── server (backend/) ────────┐
│ buttons → 16 kHz mono WAV → microSD or internal flash│  HTTP  │ FastAPI + SQLite                │
│ persistent queue, checksummed upload with retries  ──────────▶│ queue → Whisper* → Ollama*      │
│ e-ink: clock, battery, pending notes, tasks        ◀──────────│ web dashboard + Markdown export │
└──────────────────────────────────────────────────────┘  LAN   └─────────────────────────────────┘
```

\* External services on the LAN: a Wyoming Whisper server (e.g. `wyoming-faster-whisper`)
and an Ollama server. The backend container has no models and needs no GPU.

**Record first, sync later.** Recording never depends on Wi-Fi, the server or the LLM.
A note is only deleted from the device after the server confirms it received it intact.

## Hardware

| Part | Notes |
|---|---|
| [Waveshare ESP32-S3-ePaper-1.54](https://docs.waveshare.com/ESP32-S3-ePaper-1.54) **V2** (non-touch) | ESP32-S3 with 8 MB flash + 8 MB PSRAM, 200×200 e-paper, ES8311 codec with mic and speaker, RTC, microSD slot |
| microSD (optional) | FAT32. Without a card, notes go to internal flash (~90 s) |
| 3.7 V LiPo (optional) | MX1.25 connector; runs from USB-C without a battery |
| Server | any machine with Docker on the LAN for the backend, plus reachable Wyoming Whisper and Ollama servers (these need the GPU) |

The pinout was checked against Waveshare's official V2 examples. Differences from the
published docs are listed in [docs/hardware.md](docs/hardware.md).

## Layout

```
firmware/                 ESP-IDF 5.5 (C)
  components/board/       pins, power rails, battery, I2C, PCF85063 RTC, SHTC3
  components/display/     SSD1681 driver, framebuffer, fonts (DejaVu, Latin-1)
  components/buttons/     button polling and gestures (short/long/combo)
  components/audio/       ES8311 via esp_codec_dev (record / play)
  components/storage/     microSD/flash, streaming WAV writer, persistent queue with recovery
  main/                   recorder, e-ink UI, serial console
  tools/                  idf.sh / esptool.sh (native or Docker), wav_dump.py, gen_font.py
backend/                  FastAPI + SQLite; talks to external Whisper (Wyoming) and Ollama
docs/hardware.md          verified pinout and hardware notes
```

### Why ESP-IDF (not Arduino)

1. Waveshare only ships complete ESP-IDF examples for the V2 board (codec, SD, sleep) and requires IDF ≥ 5.5.
2. The ES8311 has an official Espressif driver (`esp_codec_dev`); SDMMC, OTA with rollback,
   NVS and deep sleep are native and stable in IDF, with no extra layers.
3. Pinned version (`espressif/idf:v5.5.1`) and a reproducible Docker build, nothing to install.

## Build and flash (Linux)

Run everything from `firmware/`. `tools/idf.sh` uses a native `idf.py` if present,
otherwise the `espressif/idf:v5.5.1` Docker image.

```bash
cd firmware
tools/idf.sh build                              # build
tools/idf.sh -p /dev/ttyACM0 flash              # flash the board
tools/idf.sh -p /dev/ttyACM0 monitor            # serial console (exit: Ctrl+X)
tools/esptool.sh -p /dev/ttyACM0 flash_id       # check flash size
```

- The board shows up as `/dev/ttyACM0` (native USB). Your user needs access to it
  (`uucp` group on Arch, usually `dialout` elsewhere); otherwise the scripts fall back to Docker.
- If flashing fails: hold **BOOT**, plug in USB, release BOOT and try again.
- Only **one** program can use the port at a time; the scripts warn if a monitor is already open.
- Native ESP-IDF (optional, faster):
  `git clone -b v5.5.1 --recursive https://github.com/espressif/esp-idf ~/esp/esp-idf`,
  `~/esp/esp-idf/install.sh esp32s3`, then `. ~/esp/esp-idf/export.sh` in each terminal.

## Usage

| Gesture | Action |
|---|---|
| **PWR** short | record / stop |
| **BOOT** short | next screen (home → tasks → help). The tasks screen lists the open tasks from your notes, fetched at each sync; an owner followed by `?` was deduced, not said |
| **BOOT** long (1.5 s) | sync now |
| **PWR** very long (5 s) | sleep (on battery: power off). Ignored while recording. |
| **PWR + BOOT** 10 s | factory reset (phase 7) |

Press PWR to wake from sleep. Never hold BOOT while plugging in USB: the chip enters
download mode.

### Serial console

`help`, `time [YYYY-MM-DD HH:MM:SS]` (Lisbon local time; the RTC stores UTC), `i2c`,
`sensors`, `rec [s]`, `stop`, `play`, `list`, `gain [dB]` (mic gain, default 30),
`volume [0-100]`, `wav`, `del <id>` / `del all yes` (deletes recordings that were not uploaded), `reboot`,
and for the network: `wifi <ssid> [password]` (quote names with spaces), `server http://<host>:<port>`,
`token <token>`, `net` (settings and sync state; secrets are never printed), `sync`.

### Connecting to the backend

Once per device, on the serial console:

```
wifi "My network" my-password      # 2.4 GHz networks only
server http://192.168.1.10:8000    # where the backend runs
token <DEVICE_TOKEN from the backend .env>
net
```

From then on the device uploads by itself: after each recording, every 15 minutes while
notes are pending, and on **BOOT** long. Wi-Fi is switched on only for the upload. A note
is deleted from the device only when the server answers with the same SHA-256; until then
it stays queued and is retried with backoff (15 s up to 15 min). Starting a recording
pauses any upload in progress. The device also takes its clock from the backend, so it
needs no internet access.

To copy the latest recording to your PC (with the monitor closed):

```bash
tools/wav_dump.py -p /dev/ttyACM0     # writes memo-YYYYMMDD-HHMMSS.wav and prints peak/RMS
```

## How recordings are stored

- **16 kHz, 16-bit, mono WAV**, written as a stream. A 10 s PSRAM ring buffer decouples
  the microphone from the card/flash, and the I2S DMA covers ~0.5 s of stalls.
- Target: `/sdcard/rec` when a microSD is present (checked at boot and every 20 s),
  otherwise `/flash/rec` on the internal FAT partition.
- Each note gets a unique ID `YYYYMMDD-HHMMSS-NNNN` (UTC time + NVS counter) and an
  atomically written `.meta` file with its state: `recording` → `pending` → `sent` →
  `confirmed`.
- The WAV header is updated every 2 s. If power fails mid-recording, the file is repaired
  on the next boot and the note is queued; at most ~2 s are lost.

## Status

| Phase | Status |
|---|---|
| 1. Bring-up (display, RTC, sensor, buttons, battery, sleep) | ✅ tested on hardware |
| 2. ES8311 audio (record, play, WAV export) | ✅ tested on hardware |
| 3. Persistent recording (microSD/flash), queue, UI | ✅ tested on hardware |
| 4. Minimal backend (FastAPI, Wyoming Whisper client, device simulator) | ✅ deployed and tested on the server |
| 5. Device ↔ server sync | ✅ tested on hardware |
| 6. Ollama enrichment, Markdown export, full dashboard | 🚧 implemented and tested against the real servers; deployment pending |
| 7. Power management, Wi-Fi setup portal, OTA | OTA partitions already in place |

Partitions (8 MB): `nvs` 24 KB, `otadata`, `ota_0`/`ota_1` 2.5 MB each, `storage` FAT 2.9 MB.

## Credits and licenses

- Code: [MIT](LICENSE).
- Pinout and boot order checked against Waveshare's official examples. Those examples
  have no explicit license, so **no code was copied**: the drivers were written from the
  SSD1681, PCF85063A and SHTC3 datasheets.
- [`esp_codec_dev`](https://components.espressif.com/components/espressif/esp_codec_dev)
  (Espressif, Apache-2.0), fetched by the IDF component manager.
- Bitmap fonts generated from [DejaVu Sans](https://dejavu-fonts.github.io/)
  (Bitstream Vera/DejaVu license, redistribution allowed) with `firmware/tools/gen_font.py`.
