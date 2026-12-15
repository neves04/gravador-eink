# Backend

FastAPI + SQLite in a small Docker container (~160 MB) on the LAN, e.g. on TrueNAS SCALE.
It runs **no models itself**: it connects to

- an external **Whisper** server speaking the [Wyoming protocol](https://github.com/OHF-Voice/wyoming)
  over TCP (e.g. `wyoming-faster-whisper`, as used by Home Assistant) for transcription;
- an external **Ollama** server for title, summary, tasks and tags (phase 6).

## How it works

1. The device uploads each note with `PUT /api/v1/recordings/{id}`, streamed, with a
   shared token and the SHA-256 of the file. The server stores it only if the checksum
   matches and answers with the SHA-256 it computed. The device deletes its copy only
   when that matches its own.
2. A single worker takes one note at a time (the GPU is shared): it sends the PCM to
   Whisper (`Transcribe` → `AudioStart` → `AudioChunk`… → `AudioStop` → `Transcript`)
   and stores the text before any later step, so a note is never transcribed twice.
3. If Whisper is down or times out, the note goes back to the queue and is retried after
   1, 2, 5, 15, 30 minutes, then hourly. It is never dropped. Notes interrupted by a
   restart are requeued on start-up.

States: `queued` → `transcribing` → `transcribed` (phase 6 adds the Ollama step).
`error` is only used for problems a retry cannot fix (e.g. an unsupported audio format).

## API

All endpoints except `/healthz` need `Authorization: Bearer <DEVICE_TOKEN>`.

| Method and path | Purpose |
|---|---|
| `PUT /api/v1/recordings/{id}` | upload a WAV (16 kHz, 16-bit, mono). Headers: `X-Content-SHA256` (required), `X-Recorded-At` (UTC epoch), `X-Device-Id`. `201` stored, `200` already stored (retry after a lost confirmation), `409` same id with different audio, `422` checksum mismatch, `415` not a WAV |
| `GET /api/v1/recordings` | list (newest first, transcript truncated) |
| `GET /api/v1/recordings/{id}` | one note with the full transcript |
| `GET /api/v1/recordings/{id}/audio` | the WAV |
| `POST /api/v1/recordings/{id}/retry` | put a note back in the queue now |
| `GET /api/v1/status` | counts per state |
| `GET /` | minimal read-only page (HTTP Basic auth, any user name, token as password) |
| `GET /healthz` | liveness |

## Run

```bash
cd backend
cp .env.example .env        # then edit: token, Whisper and Ollama addresses
openssl rand -hex 32        # use the output as DEVICE_TOKEN
docker compose up -d --build
curl http://<host>:8000/healthz
```

Data (SQLite database and WAV files) lives in `./data`; back up that folder. Use the
LAN address of the Whisper/Ollama servers in `.env`: inside the container, `localhost`
is the container itself.

On **TrueNAS SCALE**: put this folder on a dataset and run `docker compose` from a host
shell, or create a *Custom App* from `docker-compose.yml` with `./data` mapped to a host
path on the dataset and the variables from `.env.example`.

## Test without the device

`tools/simulate_device.py` uploads like the firmware will (streamed, checksum, retries
with backoff) and can wait for the transcript. Standard library only.

```bash
export DEVICE_TOKEN=...            # same as in .env
tools/simulate_device.py --server http://<host>:8000 --wav note.wav --wait
tools/simulate_device.py --seconds 5 --drop-at 30000   # connection drops mid-upload, then retries
tools/simulate_device.py --seconds 2 --bad-checksum    # must be refused with 422
```

## Development

```bash
docker run --rm -v "$PWD":/w -w /w python:3.12-slim \
  sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q"
```

The tests use a fake Wyoming server, so they need no Whisper, Ollama or network.

Measured against a Wyoming `faster-whisper` server (large-v3-turbo, GPU): a 5 s note in
0.3 s, a 10.5 min note in 45 s (118 of 120 sentences recognised), a 20 min note in 25 s.
