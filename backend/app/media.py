"""Audio and video files uploaded on the dashboard: probe them and convert their sound
to the recorder's format (16 kHz, 16-bit, mono WAV) with ffmpeg.

The files come from a logged-in user, but they are still parsed by ffmpeg, so its input
is limited to local files and to a fixed list of container formats: playlists (HLS,
concat and the like) that could make ffmpeg open other files or URLs are refused."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("media")

FORMATS = ("mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mp3,wav,w64,ogg,flac,aac,avi,amr,"
           "caf,aiff,asf,mpegts,mpeg,flv")
SAFE_INPUT = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS]
ACCEPT = ("audio/*,video/*,.m4a,.mp3,.wav,.ogg,.opus,.flac,.aac,.amr,.wma,.mp4,.mov,.mkv,"
          ".webm,.avi,.3gp")
# A recording dated before this, or in the future, is ignored (cameras with no clock set).
MIN_DATE = datetime(2000, 1, 1, tzinfo=timezone.utc).timestamp()


class MediaError(Exception):
    """The file cannot be used. msg is an English message id, translated by the caller."""

    def __init__(self, msg: str):
        super().__init__(msg)
        self.msg = msg


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise MediaError("ffmpeg is not installed on the server.") from None
    except subprocess.TimeoutExpired:
        raise MediaError("The file took too long to convert.") from None


def probe(path: Path, timeout: float = 60) -> dict:
    """{"duration": seconds or None, "created": UTC epoch from the file's metadata or None}.
    Raises MediaError when the file is not audio or video, or has no sound."""
    p = _run(["ffprobe", "-v", "error", *SAFE_INPUT, "-show_entries",
              "stream=codec_type:format=duration:format_tags=creation_time",
              "-of", "json", str(path)], timeout)
    if p.returncode != 0:
        raise MediaError("This file is not a supported audio or video file.")
    try:
        info = json.loads(p.stdout or b"{}")
    except ValueError:
        raise MediaError("This file is not a supported audio or video file.") from None
    if not any(st.get("codec_type") == "audio" for st in info.get("streams", [])):
        raise MediaError("This file has no sound.")
    fmt = info.get("format", {})
    created = None
    stamp = (fmt.get("tags") or {}).get("creation_time")
    if stamp:
        try:
            t = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            created = int(t.timestamp())
        except ValueError:
            pass
    try:
        duration = float(fmt["duration"])
    except (KeyError, TypeError, ValueError):
        duration = None
    return {"duration": duration, "created": created}


def to_wav(src: Path, dst: Path, timeout: float) -> None:
    """The first audio track of src, as 16 kHz, 16-bit, mono PCM WAV in dst."""
    p = _run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", *SAFE_INPUT, "-i", str(src),
              "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1",
              "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", "-y", str(dst)], timeout)
    if p.returncode != 0 or not dst.exists() or dst.stat().st_size <= 44:
        log.warning("ffmpeg failed on %s: %s", src.name, p.stderr.decode(errors="replace")[-400:])
        dst.unlink(missing_ok=True)
        raise MediaError("The sound of this file could not be converted.")


def plausible_date(ts: float | None, now: float) -> int | None:
    """A recording date from metadata or the browser, if it is believable."""
    if ts is None or not (MIN_DATE <= ts <= now + 86400):
        return None
    return int(ts)
