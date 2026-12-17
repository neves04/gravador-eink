# gravador-eink

A pocket voice-note recorder with an e-ink screen. The AI that transcribes and summarises
your notes runs on your own network.

<p align="center">
  <img src="docs/images/device.jpg" alt="The recorder: a small white case with a 1.54-inch e-ink screen showing the time and &quot;All uploaded&quot;" height="360">
  &nbsp;
  <img src="docs/images/dashboard.png" alt="The web dashboard listing notes with titles, summaries, kinds and tags" height="360">
</p>

Press a button, talk, press again to stop. The device stores the audio and, whenever
Wi-Fi is available, uploads it to a server on your own network. The server transcribes it
with a [Whisper](https://github.com/openai/whisper) server speaking the
[Wyoming protocol](https://github.com/OHF-Voice/wyoming) and generates a title, summary,
decisions, action items and tags with an [Ollama](https://ollama.com) server, also for
meetings and calls (long recordings are summarised in parts). Both run on your own
network; the backend only connects to them. The device screen shows
status, the latest note and pending tasks.

Nothing goes to the cloud: there are no API keys and no telemetry, and the audio stays on
your network.

> Version 0.7 covers recording, upload, transcription, summaries, Markdown export, the
> dashboard, a setup portal on the device, settings in the browser, OTA updates and power
> management. See [Status](#status).
>
> The recorder and the web pages speak English or European Portuguese, chosen on the
> settings page (more languages can be added: see [Languages](#languages)).

```
┌──────────────── ESP32-S3 (firmware/) ────────────────┐        ┌────── server (backend/) ────────┐
│ buttons → 16 kHz mono WAV → microSD or internal flash│  HTTP  │ FastAPI + SQLite                │
│ persistent queue, checksummed upload with retries  ──────────▶│ queue → Whisper* → Ollama*      │
│ e-ink: clock, battery, pending notes, tasks        ◀──────────│ web dashboard + Markdown export │
└──────────────────────────────────────────────────────┘  LAN   └─────────────────────────────────┘
```

\* External services on the LAN: a Wyoming Whisper server (e.g. `wyoming-faster-whisper`)
and an Ollama server. The backend container has no models and needs no GPU.

Recording never depends on Wi-Fi, the server or the LLM: the device records first and
syncs later, and deletes a note only after the server confirms it received it intact.

<details>
<summary>What a recorded meeting looks like on the dashboard</summary>

![A meeting note: summary, participants, decisions, tasks with owners and due dates, key points, open questions and the transcript](docs/images/note.png)

*Example data: every name and note in these screenshots is invented.*
</details>

## Hardware

| Part | Notes |
|---|---|
| [Waveshare ESP32-S3-ePaper-1.54](https://docs.waveshare.com/ESP32-S3-ePaper-1.54) **V2** (non-touch) | ESP32-S3 with 8 MB flash + 8 MB PSRAM, 200×200 e-paper, ES8311 codec with mic and speaker, RTC, microSD slot |
| microSD (optional) | FAT32. Without a card, notes go to internal flash (~90 s) |
| 3.7 V LiPo (optional) | MX1.25 connector; runs from USB-C without a battery |
| Server | any machine with Docker on the LAN for the backend, plus reachable Wyoming Whisper and Ollama servers (these need the GPU) |

The pinout was checked against Waveshare's official V2 examples. Differences from the
published docs are listed in [docs/hardware.md](docs/hardware.md).

## Install

On your network you need the recorder, the backend (any machine with Docker) and the
AI services the backend talks to: a Wyoming Whisper server and, optionally, Ollama, both
best on a GPU. You configure everything in the browser, not in files: the backend has a
settings page, and the recorder opens its own setup page on your phone.

### 1. Whisper and Ollama

Skip what you already run (e.g. Home Assistant's Whisper add-on speaks Wyoming).

- Whisper: any server speaking the Wyoming protocol, e.g.
  [`wyoming-faster-whisper`](https://github.com/rhasspy/wyoming-faster-whisper) (follow its
  README; default port 10300). With a GPU, a large model such as `turbo` transcribes
  Portuguese well; on CPU, pick a smaller one.
- Ollama (optional, for titles, summaries and tasks): [install it](https://ollama.com/download)
  and pull a model that handles your language well, e.g. `ollama pull qwen3:8b`. On a
  shared GPU, set the model's context once and keep it (the settings page warns if the
  loaded model uses another one).

Note their LAN addresses: the backend runs in a container, where `localhost` is the
container itself.

### 2. Backend

On the machine that will keep the notes:

```bash
git clone <this repository> gravador-eink
cd gravador-eink/backend
docker compose up -d --build            # serves on port 8000 (PORT=... to change)
docker compose logs gravador | grep setup
```

The last command prints a one-time setup code. Open `http://<server>:8000/`, enter the
code and choose the dashboard password. The *Settings* page then asks for the rest, with a
*Test connection* button for each service:

1. Whisper: host, port and spoken language. The test shows the model the server reports.
2. Ollama: the URL; after the test, pick the model from the list. Leave the URL empty to
   only transcribe.
3. General: the time zone (the recorder's clock uses it too) and the
   [languages](#languages).
4. Recorders: the server address the recorder must use and its token, which the backend
   generated for you (*Show the token* reveals it). Recorders that have synced are listed
   with their battery, signal, firmware and pending notes.
5. Firmware: upload a new `gravador-*-ota.bin` and the recorders install it by themselves.
6. The dashboard password.

<details>
<summary>The settings page</summary>

![Settings page: Whisper and Ollama with connection tests, time zone and languages, recorders with their last report](docs/images/settings.png)
</details>

Data (database, audio, Markdown notes) lives in `backend/data/`: back up that folder.
An optional `.env` (see `backend/.env.example`) can give the initial values; anything
saved on the settings page takes their place. More in [backend/README.md](backend/README.md).

### 3. Firmware

From a release, with Chrome or Edge, nothing to install:

1. Download `gravador-<version>-full.bin` from the latest release.
2. Plug the board in by USB-C, open [esptool-js](https://espressif.github.io/esptool-js/),
   *Connect* and pick the port (`USB JTAG/serial debug unit`).
3. Flash address `0x0`, choose the file, *Program*. When it finishes, press the board's
   reset or unplug and replug it.

If the port does not show up: hold **BOOT**, plug in USB, release BOOT and connect again.
To build it yourself, see [Build and flash](#build-and-flash-linux).

### 4. Connect the recorder

1. On the recorder, hold **BOOT for 5 s**. The screen shows a QR code, a network name
   (`gravador-xxxxxx`) and a password.
2. Scan the QR code with the phone camera (or join that network by hand). The setup page
   opens by itself; if not, go to `http://192.168.4.1`. Phones may complain that the
   network has no internet: stay connected.
3. Pick your Wi-Fi (2.4 GHz only), enter its password, the server address and the token
   from step 2.4, and press *Save and test*. The page has an English/Português
   switch at the top, which also changes the recorder's screen.
4. The recorder tries the Wi-Fi and the server and shows the result on the screen and on
   the page: *All set!*, or what is wrong (password, server unreachable, token).
   *Finish* closes the setup network.

Done: record with **PWR**. Notes appear on the dashboard a little after each recording.
To change any setting later, BOOT 5 s again; empty password/token fields keep the saved
ones.

### Languages

English and European Portuguese, set under *Settings → General*:

| Setting | Applies to | Default |
|---|---|---|
| Dashboard language | dashboard and settings pages | the browser's language |
| Recorder language | recorder screen and setup page, sent at each sync | each recorder keeps its own (English on a new one; the setup page has a switch) |
| Summary language | titles, summaries, tasks and Markdown files written by the model | the spoken language set for Whisper |

The spoken language (*Whisper → Spoken language*) is separate: a recording can be in one
language and its summary in another. To add a language: a catalog in
`backend/app/i18n.py` (the test suite lists missing strings), the prompts in
`backend/app/llm.py` and the Markdown headings in `backend/app/markdown.py`; on the
recorder, `L(...)` in `firmware/main/lang.h` takes one text per language. Screen fonts
cover Latin-1 only.

### Updating

- Backend: `git pull`, then `docker compose up -d --build` in `backend/`. Data and
  settings are kept.
- Recorders: upload `gravador-<version>-ota.bin` on the settings page. Each recorder
  installs it at its next sync when idle, with nothing left to upload and enough battery.
  If the new firmware fails to start or to reach the server, it goes back to the previous
  one by itself.

### Troubleshooting

| Screen or page says | Check |
|---|---|
| *Network not found* | the name of the network; 5 GHz-only networks are not supported |
| *Wrong Wi-Fi password* | the Wi-Fi password (BOOT 5 s to fix it) |
| *Server unreachable* | the server address must be the machine's LAN IP and port, not `localhost`; firewall |
| *Invalid token* | copy the token again from the settings page (it changed if it was renewed) |
| Notes stay *queued* on the dashboard | Whisper test on the settings page; the note is retried by itself |
| Lost setup code | `docker compose logs gravador \| grep setup` (a new one appears after a restart) |

## Layout

```
firmware/                 ESP-IDF 5.5 (C)
  components/board/       pins, power rails, battery, I2C, PCF85063 RTC, SHTC3
  components/display/     SSD1681 driver, framebuffer, fonts (DejaVu, Latin-1)
  components/buttons/     button polling and gestures (short/long/combo)
  components/audio/       ES8311 via esp_codec_dev (record / play)
  components/storage/     microSD/flash, streaming WAV writer, persistent queue with recovery
  main/                   recorder, e-ink UI, serial console
  main/portal.c           setup page served by the recorder (own Wi-Fi network + captive DNS)
  tools/                  idf.sh / esptool.sh (native or Docker), release.sh, wav_dump.py, gen_font.py,
                          screens/render.sh (README screen images from the real UI code)
backend/                  FastAPI + SQLite; talks to external Whisper (Wyoming) and Ollama
docs/hardware.md          verified pinout and hardware notes
docs/images/              README pictures (photo without metadata; screenshots from example data)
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
tools/release.sh                                # dist/: full image (0x0) + OTA image
```

- The board shows up as `/dev/ttyACM0` (native USB). Your user needs access to it
  (`uucp` group on Arch, usually `dialout` elsewhere); otherwise the scripts fall back to Docker.
- If flashing fails: hold **BOOT**, plug in USB, release BOOT and try again.
- Only one program can use the port at a time; the scripts warn if a monitor is already open.
- Native ESP-IDF (optional, faster):
  `git clone -b v5.5.1 --recursive https://github.com/espressif/esp-idf ~/esp/esp-idf`,
  `~/esp/esp-idf/install.sh esp32s3`, then `. ~/esp/esp-idf/export.sh` in each terminal.

## Usage

| Gesture | Action |
|---|---|
| **PWR** short | record / stop |
| **BOOT** short | next screen (home → tasks → help). The tasks screen lists the open tasks from your notes, fetched at each sync; an owner followed by `?` was deduced, not said |
| **BOOT** long (1.5 s) | sync now |
| **BOOT** very long (5 s) | open / close the setup page (Wi-Fi, server, token) |
| **PWR** very long (5 s) | sleep. Ignored while recording. |
| **PWR + BOOT** 10 s | forget the Wi-Fi, server and token and open the setup page. Recordings are kept and uploaded once it is set up again |

![The recorder's screens: home, recording, tasks and setup with its QR code](docs/images/screens.png)

*Home, recording, tasks and setup screens, rendered from the firmware's own drawing code.*

Press PWR to wake from sleep. Never hold BOOT while plugging in USB: the chip enters
download mode. PWR always records, also from the setup page (which then closes).

### Notes from files

The recorder is not the only way in. On the dashboard, *Upload* takes audio and video
files: a voice message, a call or meeting recorded on the phone or computer, a video. The
server keeps only the sound (converted with ffmpeg, which the Docker image includes) and
the note goes through the same queue as a recording. Accepted: m4a, mp3, wav, ogg/opus,
flac, aac, amr, wma, mp4, mov, mkv, webm, avi and 3gp, up to 4 GB per file
(`MAX_MEDIA_UPLOAD_MB`). The note's date comes from the file's metadata or, failing that,
its modification time; uploading the same file again opens the note it already made.

### Battery

- After 10 idle minutes on battery the recorder goes to sleep (not while plugged into a
  PC). If notes are still waiting to upload, it wakes every 30 minutes, tries without
  touching the screen and sleeps again.
- Below about 3.45 V no recording starts (*Battery low*); below 3.35 V a recording in
  progress is closed properly and kept, and the recorder sleeps until it is charged.
- Firmware updates wait for at least 3.7 V or USB power.

### Serial console

`help`, `time [YYYY-MM-DD HH:MM:SS]` (local time; the RTC stores UTC), `i2c`,
`sensors`, `rec [s]`, `stop`, `play`, `list`, `gain [dB]` (mic gain, default 30),
`volume [0-100]`, `wav`, `del <id>` / `del all yes` (deletes recordings that were not uploaded), `reboot`,
and for the network: `wifi <ssid> [password]` (quote names with spaces), `server http://<host>:<port>`,
`token <token>`, `net` (settings and sync state; secrets are never printed), `sync`.

### Connecting from the console

The setup page (BOOT 5 s) is the easy way. The same settings on the serial console:

```
wifi "My network" my-password      # 2.4 GHz networks only
server http://192.168.1.10:8000    # where the backend runs
token <token from the settings page>
net
```

The device uploads by itself: after each recording, every 15 minutes while notes are
pending, and on **BOOT** long. Wi-Fi is switched on only for the upload. A note is
deleted from the device only when the server answers with the same SHA-256; until then it
stays queued and is retried with backoff (15 s up to 15 min). Starting a recording pauses
any upload in progress. The device takes its clock and time zone from the backend, so it
needs no internet access. On the console, `portal` opens the setup page, `lang en|pt`
switches the language and `sleep [s]` puts the recorder to sleep (waking after `s` seconds
if given).

To copy the latest recording to your PC (with the monitor closed):

```bash
tools/wav_dump.py -p /dev/ttyACM0     # writes memo-YYYYMMDD-HHMMSS.wav and prints peak/RMS
```

## How recordings are stored

- Audio is 16 kHz, 16-bit, mono WAV, written as a stream. A 10 s PSRAM ring buffer decouples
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
| 1. Bring-up (display, RTC, sensor, buttons, battery, sleep) | tested on hardware |
| 2. ES8311 audio (record, play, WAV export) | tested on hardware |
| 3. Persistent recording (microSD/flash), queue, UI | tested on hardware |
| 4. Minimal backend (FastAPI, Wyoming Whisper client, device simulator) | deployed and tested on the server |
| 5. Device ↔ server sync | tested on hardware |
| 6. Ollama enrichment, Markdown export, full dashboard | deployed and tested |
| 7. Setup portal, settings page, OTA, power management, install guide | tested on hardware |

Partitions (8 MB): `nvs` 24 KB, `otadata`, `ota_0`/`ota_1` 2.5 MB each, `storage` FAT 2.9 MB.

## Credits and licenses

- Inspiration: Paul Lagier's video
  [I Built a Minimalist AI Note Device](https://www.youtube.com/watch?v=3t0k7E7WiOQ). That
  build relies on external AI APIs; this project set out to do the same job entirely on
  your own network instead. Nothing from the video (code, design or assets) was used.
- Code: [MIT](LICENSE).
- Pinout and boot order checked against Waveshare's official examples. Those examples
  have no explicit license, so no code was copied from them: the drivers were written from the
  SSD1681, PCF85063A and SHTC3 datasheets.
- [`esp_codec_dev`](https://components.espressif.com/components/espressif/esp_codec_dev)
  (Espressif, Apache-2.0), fetched by the IDF component manager.
- [`espressif/qrcode`](https://components.espressif.com/components/espressif/qrcode)
  (Espressif, Apache-2.0), which wraps Project Nayuki's
  [QR Code generator](https://www.nayuki.io/page/qr-code-generator-library) (MIT), for the
  setup QR code. Fetched by the IDF component manager.
- Bitmap fonts generated from [DejaVu Sans](https://dejavu-fonts.github.io/)
  (Bitstream Vera/DejaVu license, redistribution allowed) with `firmware/tools/gen_font.py`.
