"""Minimal WAV header parsing (the device writes plain 44-byte PCM headers)."""
import struct


def duration_s(path) -> float | None:
    """Duration of a PCM WAV, or None if the header is not a valid PCM WAV."""
    with open(path, "rb") as f:
        head = f.read(4096)
        f.seek(0, 2)
        size = f.tell()
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return None
    pos, fmt, data_at, data_len = 12, None, None, None
    while pos + 8 <= len(head):
        cid, clen = head[pos:pos + 4], struct.unpack_from("<I", head, pos + 4)[0]
        if cid == b"fmt " and pos + 24 <= len(head):
            fmt = struct.unpack_from("<HHIIHH", head, pos + 8)
        elif cid == b"data":
            data_at, data_len = pos + 8, clen
            break
        pos += 8 + clen + (clen & 1)
    if not fmt or data_at is None:
        return None
    _, channels, rate, _, _, bits = fmt
    frame = channels * bits // 8
    if not rate or not frame:
        return None
    # Trust the file size over the header: an interrupted recording may still be
    # uploaded with a stale data length.
    data_len = min(data_len, size - data_at) if data_len else size - data_at
    return round(data_len / frame / rate, 2)

