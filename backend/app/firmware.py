"""Firmware images for over-the-air updates.

The settings page accepts the application image built by ESP-IDF (build/gravador.bin).
Its version is read from the image itself (esp_app_desc_t, set by PROJECT_VER in
firmware/CMakeLists.txt), so the server never needs to be told what it is. Devices
compare it with their own version at every sync and update themselves when it differs.
"""
import hashlib
import os
import re
import struct
from pathlib import Path

from .db import DB

IMAGE_MAGIC = 0xE9
APP_DESC_MAGIC = 0xABCD5432
APP_DESC_OFFSET = 24 + 8  # image header + first segment header
PROJECT_NAME = "gravador"
MAX_SIZE = 2_500 * 1024  # one OTA partition (2.5 MB)


class BadImage(ValueError):
    """msg is an English source string with {placeholders}; kw fills them (see i18n.py)."""

    def __init__(self, msg: str, **kw):
        super().__init__(msg.format(**kw))
        self.msg, self.kw = msg, kw


def parse(data: bytes) -> dict:
    """Validates an ESP32 application image and returns its description."""
    if len(data) < APP_DESC_OFFSET + 256 or data[0] != IMAGE_MAGIC:
        raise BadImage("this is not an ESP32 firmware image (gravador.bin)")
    if len(data) > MAX_SIZE:
        raise BadImage("image too large ({kb} KB, at most {max_kb} KB)", kb=len(data) // 1024,
                       max_kb=MAX_SIZE // 1024)
    magic, = struct.unpack_from("<I", data, APP_DESC_OFFSET)
    if magic != APP_DESC_MAGIC:
        raise BadImage("image without an application description: is it build/gravador.bin?")

    def field(off: int, n: int) -> str:
        return data[APP_DESC_OFFSET + off:APP_DESC_OFFSET + off + n].split(b"\0")[0].decode(errors="replace")
    desc = {"version": field(16, 32), "project": field(48, 32),
            "built": f"{field(96, 16)} {field(80, 16)}", "idf": field(112, 32)}
    if desc["project"] != PROJECT_NAME:
        raise BadImage("firmware of another project ({project}), not of the recorder",
                       project=repr(desc["project"]))
    if not re.fullmatch(r"[\w.+-]{1,31}", desc["version"]):
        raise BadImage("invalid version in the image")
    return desc


def publish(db: DB, fw_dir: Path, data: bytes) -> dict:
    desc = parse(data)
    sha = hashlib.sha256(data).hexdigest()
    name = f"gravador-{desc['version']}.bin"
    tmp = fw_dir / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, fw_dir / name)
    old = current(db)
    for k, v in (("file", name), ("version", desc["version"]), ("sha256", sha),
                 ("size", str(len(data))), ("built", desc["built"]), ("idf", desc["idf"])):
        db.config_set(f"firmware_{k}", v)
    if old and old["file"] != name:
        (fw_dir / old["file"]).unlink(missing_ok=True)
    return current(db)


def withdraw(db: DB, fw_dir: Path):
    old = current(db)
    for k in ("file", "version", "sha256", "size", "built", "idf"):
        db.config_set(f"firmware_{k}", None)
    if old:
        (fw_dir / old["file"]).unlink(missing_ok=True)


def current(db: DB) -> dict | None:
    name = db.config_get("firmware_file")
    if not name:
        return None
    return {"file": name, "version": db.config_get("firmware_version"),
            "sha256": db.config_get("firmware_sha256"), "size": int(db.config_get("firmware_size") or 0),
            "built": db.config_get("firmware_built"), "idf": db.config_get("firmware_idf")}
