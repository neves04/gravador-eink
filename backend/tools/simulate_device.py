#!/usr/bin/env python3
"""Device simulator: uploads a recording exactly like the firmware will (phase 5)
and checks the confirmation. Standard library only.

Examples:
  simulate_device.py --server http://localhost:8000 --wav note.wav --wait
  simulate_device.py --seconds 5              # synthetic tone, no file needed
  simulate_device.py --seconds 5 --drop-at 30000   # Wi-Fi drops mid-upload, then retries
  simulate_device.py --seconds 2 --bad-checksum    # server must refuse (422)
The token comes from --token or the DEVICE_TOKEN environment variable.
"""
import argparse
import hashlib
import http.client
import io
import json
import math
import os
import struct
import sys
import time
import urllib.parse
from datetime import datetime, timezone

CHUNK = 8192


def make_wav(seconds: float, rate: int = 16000) -> bytes:
    n = int(seconds * rate)
    pcm = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(n))
    hdr = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1,
                      rate, rate * 2, 2, 16, b"data", len(pcm))
    return hdr + pcm


def connect(url):
    u = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.hostname, u.port, timeout=30), u.path.rstrip("/")


def upload(server, token, rec_id, data, sha, recorded_at, drop_at=None):
    conn, base = connect(server)
    conn.putrequest("PUT", f"{base}/api/v1/recordings/{rec_id}")
    for k, v in {"Authorization": f"Bearer {token}", "Content-Type": "audio/wav",
                 "Content-Length": str(len(data)), "X-Content-SHA256": sha,
                 "X-Recorded-At": str(recorded_at), "X-Device-Id": "simulator"}.items():
        conn.putheader(k, v)
    conn.endheaders()
    sent = 0
    for off in range(0, len(data), CHUNK):  # streamed, like the device
        part = data[off:off + CHUNK]
        if drop_at is not None and sent + len(part) > drop_at:
            conn.send(part[:drop_at - sent])
            conn.sock.close()
            return None, f"connection dropped after {drop_at} bytes (simulated)"
        conn.send(part)
        sent += len(part)
    r = conn.getresponse()
    body = r.read().decode()
    conn.close()
    return r.status, body


def get(server, token, path):
    conn, base = connect(server)
    conn.request("GET", base + path, headers={"Authorization": f"Bearer {token}"})
    r = conn.getresponse()
    body = r.read().decode()
    conn.close()
    return r.status, (json.loads(body) if body.startswith(("{", "[")) else body)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=os.environ.get("SERVER", "http://localhost:8000"))
    ap.add_argument("--token", default=os.environ.get("DEVICE_TOKEN"))
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--wav", help="WAV file to upload")
    src.add_argument("--seconds", type=float, default=3, help="length of a synthetic tone")
    ap.add_argument("--id", help="recording id (default: device-style id from the current time)")
    ap.add_argument("--drop-at", type=int, help="cut the first attempt after N bytes, then retry")
    ap.add_argument("--bad-checksum", action="store_true", help="send a wrong SHA-256")
    ap.add_argument("--wait", action="store_true", help="wait for the transcription and print it")
    a = ap.parse_args()
    if not a.token:
        sys.exit("missing token: use --token or set DEVICE_TOKEN")

    data = open(a.wav, "rb").read() if a.wav else make_wav(a.seconds)
    sha = hashlib.sha256(data).hexdigest()
    now = datetime.now(timezone.utc)
    rec_id = a.id or now.strftime("%Y%m%d-%H%M%S-") + f"{int(time.time() * 1000) % 10000:04d}"
    claimed = "0" * 64 if a.bad_checksum else sha
    print(f"uploading {rec_id}: {len(data)} bytes, sha256 {sha[:16]}...")

    delay, attempt, drop = 1, 0, a.drop_at
    while True:
        attempt += 1
        try:
            status, body = upload(a.server, a.token, rec_id, data, claimed, int(now.timestamp()), drop)
        except OSError as e:
            status, body = None, str(e)
        drop = None
        if status is None or status >= 500:
            if attempt >= 6:
                sys.exit(f"giving up after {attempt} attempts: {body}")
            print(f"  attempt {attempt} failed ({body}); retrying in {delay} s")
            time.sleep(delay)
            delay = min(delay * 2, 60)  # exponential backoff, as on the device
            continue
        break

    print(f"  HTTP {status}: {body}")
    if status not in (200, 201):
        sys.exit(0 if a.bad_checksum and status == 422 else 1)
    conf = json.loads(body)
    if conf.get("sha256") != sha:
        sys.exit("confirmation does not match the local checksum: keep the local copy")
    print("  confirmed: the device may now delete its local copy")

    if a.wait:
        shown, deadline = False, None
        while True:
            st, rec = get(a.server, a.token, f"/api/v1/recordings/{rec_id}")
            if rec.get("transcript") is not None and not shown:
                print(f"  transcribed: {rec['transcript']}")
                shown, deadline = True, time.time() + 600
            if rec["status"] in ("done", "error"):
                break
            if deadline and time.time() > deadline:
                print("  no summary after 10 minutes (is OLLAMA_URL set? see the server log)")
                return
            time.sleep(2)
        if rec["status"] == "error":
            print(f"  error: {rec.get('error')}")
            return
        note = rec.get("note")
        if note:
            print(f"  title: {note['title']} ({note['kind']})")
            print(f"  summary: {note['summary']}")
            for t in note["tasks"]:
                who = f" [{t['owner']}{'?' if t['owner_inferred'] else ''}]" if t.get("owner") else ""
                print(f"  task: {t['text']}{who}{' (' + t['due'] + ')' if t.get('due') else ''}")


if __name__ == "__main__":
    main()
