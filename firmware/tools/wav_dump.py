#!/usr/bin/env python3
"""Pulls the latest recording from the board over the serial port and saves it as WAV.

Usage: tools/wav_dump.py [-p /dev/ttyACM0] [-o file.wav]
Close the monitor first (the port can only have one reader). Standard library only.
"""
import argparse
import base64
import datetime
import math
import os
import re
import select
import shutil
import struct
import subprocess
import sys
import termios
import time
import tty
import zlib

BEGIN = re.compile(rb"=====WAV-BEGIN (\d+) ([0-9a-f]{8})=====")
END = b"=====WAV-END====="
IDF_IMAGE = os.environ.get("IDF_IMAGE", "espressif/idf:v5.5.1")
B64 = re.compile(rb"^[A-Za-z0-9+/=]+$")


def read_until(fd, marker, timeout, buf=b""):
    """Reads until 'marker' shows up; 'timeout' only counts time without data."""
    last = time.monotonic()
    while marker not in buf:
        r, _, _ = select.select([fd], [], [], 0.5)
        if r:
            chunk = os.read(fd, 65536)
            if chunk:
                buf += chunk
                last = time.monotonic()
        if time.monotonic() - last > timeout:
            tail = buf[-400:].decode("utf-8", "replace")
            sys.exit(f"No answer from the board for {timeout} s. Last data received:\n{tail!r}")
    return buf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--port", default="/dev/ttyACM0")
    ap.add_argument("-o", "--out")
    ap.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()

    try:
        busy = subprocess.run(["pgrep", "-f", f"idf_monitor.py -p {a.port}"], capture_output=True).returncode == 0
    except FileNotFoundError:
        busy = False
    if busy:
        sys.exit("A monitor is open on that port: close it first (Ctrl+X or docker stop).")

    if not os.access(a.port, os.R_OK | os.W_OK) and not os.path.exists("/.dockerenv"):
        # No direct access to the port (missing uucp/dialout group): rerun this script in the IDF container.
        print("No direct permission on the port; using Docker...", file=sys.stderr)
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = os.path.abspath(a.out or datetime.datetime.now().strftime("memo-%Y%m%d-%H%M%S.wav"))
        tmp = ".wav_dump.tmp"
        cmd = ["docker", "run", "--rm", "-v", f"{here}:/w", "-w", "/w",
               "--device", a.port, "--group-add", str(os.stat(a.port).st_gid),
               "-u", f"{os.getuid()}:{os.getgid()}", IDF_IMAGE,
               "python3", "tools/wav_dump.py", "-p", a.port, "-o", tmp, "--quiet"]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        rc = res.returncode
        # The IDF image entrypoint prints a banner on stderr; show only the rest.
        banner = re.compile(r"^(\*|Checking|Python \d|\"python3\"|Activating|Setting IDF|Done!|Go to the|\s*idf\.py build|\s*$)")
        for line in res.stderr.splitlines():
            if not banner.match(line):
                print(line, file=sys.stderr)
        if rc == 0:
            shutil.move(os.path.join(here, tmp), out)
            print_summary(out)
        sys.exit(rc)

    fd = os.open(a.port, os.O_RDWR | os.O_NOCTTY)
    try:
        tty.setraw(fd)
        termios.tcflush(fd, termios.TCIFLUSH)
        os.write(fd, b"\r\nwav\r\n")
        buf = read_until(fd, b"=====WAV-", 10)
        if b"WAV-NONE" in buf and not BEGIN.search(buf):
            sys.exit("The board has no recording (record one first with PWR).")
        buf = read_until(fd, END, 10, buf)
    finally:
        os.close(fd)

    m = BEGIN.search(buf)
    if not m:
        sys.exit("WAV start marker not found in the reply.")
    size, crc = int(m.group(1)), int(m.group(2), 16)
    body = buf[m.end():buf.index(END, m.end())]
    data = base64.b64decode(b"".join(l.strip() for l in body.splitlines() if B64.match(l.strip())))

    if len(data) != size:
        sys.exit(f"Wrong size: got {len(data)} bytes, expected {size}.")
    if zlib.crc32(data) != crc:
        print("WARNING: CRC mismatch (the file may be corrupted).", file=sys.stderr)

    out = a.out or datetime.datetime.now().strftime("memo-%Y%m%d-%H%M%S.wav")
    with open(out, "wb") as f:
        f.write(data)
    if not a.quiet:
        print_summary(out)


def print_summary(path):
    with open(path, "rb") as f:
        data = f.read()
    rate = struct.unpack_from("<I", data, 24)[0]
    secs = (len(data) - 44) / (rate * 2)
    pcm = struct.unpack_from(f"<{(len(data) - 44) // 2}h", data, 44)
    peak = max((abs(v) for v in pcm), default=0)
    rms = math.sqrt(sum(v * v for v in pcm) / len(pcm)) if pcm else 0
    db = lambda v: 20 * math.log10(v / 32768) if v else -99
    clip = sum(1 for v in pcm if abs(v) >= 32767)
    print(f"Saved {path}: {secs:.1f} s, {rate} Hz, mono 16-bit")
    print(f"Peak {db(peak):.1f} dBFS | RMS {db(rms):.1f} dBFS | clipped samples {clip}")
    print(f"Listen with: mpv '{path}'")


if __name__ == "__main__":
    main()
