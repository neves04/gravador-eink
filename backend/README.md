# Backend

FastAPI + SQLite in Docker on the LAN (e.g. TrueNAS SCALE). It does not run any model
itself: it connects to an external Whisper server over the Wyoming protocol (TCP) for
transcription and to an external Ollama server for title, summary, tasks and tags.
Starts in phase 4.
