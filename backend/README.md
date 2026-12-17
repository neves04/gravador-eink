# Backend

FastAPI + SQLite in a small Docker container (~160 MB) on the LAN, e.g. on TrueNAS SCALE.
It runs **no models itself**: it connects to

- an external **Whisper** server speaking the [Wyoming protocol](https://github.com/OHF-Voice/wyoming)
  over TCP (e.g. `wyoming-faster-whisper`, as used by Home Assistant) for transcription;
- an external **Ollama** server for title, summary, decisions, tasks and tags.

It also writes every note as a Markdown file and serves a small web dashboard.

## How it works

1. The device uploads each note with `PUT /api/v1/recordings/{id}`, streamed, with a
   shared token and the SHA-256 of the file. The server stores it only if the checksum
   matches and answers with the SHA-256 it computed. The device deletes its copy only
   when that matches its own.
   Notes can also come from audio or video files uploaded on the dashboard
   (`/upload`, `app/uploads.py`): the file is streamed to disk, ffmpeg extracts its first
   audio track as 16 kHz mono WAV (`app/media.py`, local files and a fixed list of
   formats only), the original is deleted and the note joins the same queue.
2. A single worker takes one note at a time (the GPU is shared): it sends the PCM to
   Whisper (`Transcribe` → `AudioStart` → `AudioChunk`… → `AudioStop` → `Transcript`)
   and stores the text before any later step, so a note is never transcribed twice.
3. The transcript then goes to Ollama (`/api/chat`, `think=false`, `keep_alive=-1`, a
   JSON Schema in `format`, temperature 0). The answer is validated with Pydantic and
   retried once if invalid. It gives a title, the kind of note (note, meeting, call…),
   a summary, participants, key points, decisions, tasks (with owner and due date when
   said), open questions and tags.
4. If Whisper or Ollama is down or times out, the note goes back to its queue and is
   retried after 1, 2, 5, 15, 30 minutes, then hourly. It is never dropped. Work
   interrupted by a restart is requeued on start-up. After 3 invalid Ollama answers the
   note is marked `error` (the transcript is kept; "Refazer resumo" tries again).
5. The note is written to `NOTES_DIR/YYYY/MM/YYYY-MM-DD HHMM <title>.md`. `NOTES_DIR` can be
   a folder that Obsidian or another notes app also reads (mount it into the container).
   The server keeps the SHA-256 of each file it writes: once a file is edited, moved or
   deleted there, the server leaves it alone (no overwrite on *Redo summary* or a ticked
   task, no deletion with the note).

States: `queued` → `transcribing` → `transcribed` → `summarizing` → `done`. Without
`OLLAMA_URL`, notes stop at `transcribed`. `error` is only used for problems a retry
cannot fix (e.g. an unsupported audio format).

### Meetings and calls

- **Long recordings.** A transcript too long for the model's context (`OLLAMA_NUM_CTX`
  16384 holds roughly 45 minutes of speech) is summarised in consecutive parts and the
  partial results are merged in a final call.
- **Who said what.** Whisper (over Wyoming) returns plain text without speakers. The
  model deduces speakers and task owners from the content (names, replies to a question
  addressed to someone, grammatical gender). Deductions are shown as *(provável)* in the
  dashboard and Markdown, and with `?` on the device. Names that never occur in the
  transcript are removed. Expect mistakes: in tests the owner was right or left empty
  most of the time, but not always. Reliable speaker labels would need diarization of
  the audio, which this backend does not do.

## API

All endpoints except `/healthz` need `Authorization: Bearer <token>` (the device token from the settings page).

| Method and path | Purpose |
|---|---|
| `PUT /api/v1/recordings/{id}` | upload a WAV (16 kHz, 16-bit, mono). Headers: `X-Content-SHA256` (required), `X-Recorded-At` (UTC epoch), `X-Device-Id`. `201` stored, `200` already stored (retry after a lost confirmation), `409` same id with different audio, `422` checksum mismatch, `415` not a WAV |
| `GET /api/v1/recordings` | list (newest first, transcript truncated) |
| `GET /api/v1/recordings/{id}` | one note with the full transcript |
| `GET /api/v1/recordings/{id}/audio` | the WAV |
| `POST /api/v1/recordings/{id}/retry?stage=transcript\|summary` | run a stage again now |
| `DELETE /api/v1/recordings/{id}` | delete the note, its audio, tasks and Markdown file |
| `GET /api/v1/tasks?open=true&limit=50` | tasks from the summaries, newest notes first (the device shows them) |
| `POST /api/v1/tasks/{id}/done?done=true` | tick off (or reopen) a task |
| `GET /api/v1/status` | counts per state, open tasks, the server time and time zone (POSIX `tz`; the device sets its clock from them) and the published firmware, and `lang` when a recorder language is set. Optional headers `X-Device-Id`, `X-Firmware`, `X-Battery-Mv`, `X-Rssi`, `X-Pending` are shown on the settings page |
| `GET /api/v1/firmware` | the published firmware image |
| `GET /healthz` | liveness |

### Dashboard

`http://<host>:<port>/`, HTTP Basic auth with any user name and the password chosen on
the first-run page. Search across titles, summaries and transcripts, filter by kind or
tag, read a note with its audio, tick off tasks, redo the transcript or the summary,
download the Markdown, delete. *Definições* holds the settings. Actions are POST forms
accepted only from the dashboard itself (Origin/Referer check). Serve it on the LAN
only; it has no HTTPS of its own.

## Run

```bash
cd backend
docker compose up -d --build                 # port 8000; PORT=30800 docker compose ... to change
docker compose logs gravador | grep setup     # one-time setup code
```

Open `http://<host>:8000/`, enter the setup code and choose the dashboard password
(after 10 wrong codes a new one is printed). Then set Whisper, Ollama, time zone and the
firmware on the settings page (`/settings`); the device token is generated on first
start and shown there. Settings live in the database (table `config`).

Optionally, an `.env` next to `docker-compose.yml` (see `.env.example`) gives initial
values for the services, time zone and languages; once a value is saved on the
settings page, the saved one is used (an empty saved value too, e.g. no Ollama URL).
`DEVICE_TOKEN` and `DASHBOARD_PASSWORD` set there stay fixed. A `.env` from earlier
versions keeps working: `DEVICE_TOKEN` and `DASHBOARD_PASSWORD` are honoured, and without
`DASHBOARD_PASSWORD` the dashboard still accepts `DEVICE_TOKEN` as its password.

Data (SQLite database, WAV files and the Markdown notes in `notes/`) lives in `./data`;
back up that folder.

On **TrueNAS SCALE**: put this folder on a dataset and run `docker compose` from a host
shell, or create a *Custom App* from `docker-compose.yml` with `./data` mapped to a host
path on the dataset.

### Firmware updates (OTA)

Upload `gravador-<version>-ota.bin` (from a release or `firmware/tools/release.sh`) on the
settings page. The file is checked (ESP32 app image of the `gravador` project) and kept
in `data/firmware/`. `GET /api/v1/status` announces its version, size and SHA-256 and
`GET /api/v1/firmware` serves it; each recorder installs it when idle, with nothing to
upload and enough battery, checks the SHA-256 and rolls back by itself if the new
firmware does not reach the server. Removing the file stops the rollout.

## Test without the device

`tools/simulate_device.py` uploads like the firmware will (streamed, checksum, retries
with backoff) and can wait for the transcript. Standard library only.

```bash
export DEVICE_TOKEN=...            # the token from the settings page
tools/simulate_device.py --server http://<host>:8000 --wav note.wav --wait
tools/simulate_device.py --seconds 5 --drop-at 30000   # connection drops mid-upload, then retries
tools/simulate_device.py --seconds 2 --bad-checksum    # must be refused with 422
```

## README screenshots

`tools/demo_screenshots.py` fills a throw-away backend with invented example notes and
writes `docs/images/{dashboard,note,settings}.png` with a headless Chromium-based browser
and ImageMagick. Never take README screenshots from a real installation.

## Development

```bash
docker run --rm -v "$PWD":/w -w /w python:3.12-slim \
  sh -c "apt-get update -qq && apt-get install -y -qq ffmpeg >/dev/null &&
         pip install -q -r requirements-dev.txt && python -m pytest -q -p no:cacheprovider"
```

The tests use a fake Wyoming server and a fake Ollama, so they need no GPU or network.

Measured against a Wyoming `faster-whisper` server (large-v3-turbo, GPU): a 5 s note in
0.3 s, a 10.5 min note in 45 s (118 of 120 sentences recognised), a 20 min note in 25 s.
Summaries with `qwen3.5` 9B (Q8) on an RTX 4060 Ti: 15–40 s per note; a transcript
split in 3 parts took 100 s.
