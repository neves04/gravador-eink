#!/usr/bin/env python3
"""Screenshots of the dashboard for the README (docs/images/), from invented example notes.

Starts the backend in a throw-away data folder, fills it with example notes (every name
and note is made up), saves the pages as HTML and photographs them with a headless
Chromium-based browser (chromium, google-chrome or brave; or set BROWSER).
Needs ImageMagick. Run from backend/: tools/demo_screenshots.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
IMAGES = BACKEND.parent / "docs" / "images"
sys.path.insert(0, str(BACKEND))
work = Path(tempfile.mkdtemp(prefix="gravador-shots-"))
os.environ["DATA_DIR"] = str(work / "data")
for k in ("WHISPER_HOST", "OLLAMA_URL", "DEVICE_TOKEN", "DASHBOARD_PASSWORD", "NOTES_DIR"):
    os.environ.pop(k, None)

from fastapi.testclient import TestClient  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

app = create_app(Settings(), start_worker=False)
db, rt = app.state.db, app.state.runtime
rt.set_password("demo-password")
rt.update({"whisper_host": "192.168.1.10", "whisper_port": "10300", "whisper_language": "en",
           "ollama_url": "http://192.168.1.10:11434", "ollama_model": "qwen3:8b", "timezone": "Europe/Lisbon"})
now = int(time.time())

def note(i, ago_min, dur, kind, title, summary, tags, tasks=(), decisions=(), points=(), people=(), questions=(),
         transcript="", status="done"):
    rid = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now - ago_min * 60)) + f"-{i:04d}"
    n = {"title": title, "kind": kind, "summary": summary, "participants": [{"name": p, "evidence": e} for p, e in people],
         "key_points": [{"text": t, "speaker": s, "speaker_inferred": inf} for t, s, inf in points],
         "decisions": list(decisions), "open_questions": list(questions), "tags": list(tags),
         "tasks": [{"text": t, "owner": o, "owner_inferred": inf, "due": d} for t, o, inf, d in tasks]}
    rec = {"id": rid, "device_id": "gravador-a1b2c3", "sha256": "0" * 64, "bytes": dur * 32000, "duration_s": dur,
           "recorded_at": now - ago_min * 60, "received_at": now - ago_min * 60 + 30, "status": status,
           "transcript": transcript or summary}
    if status == "done":
        rec.update(title=title, kind=kind, note_json=json.dumps(n))
    db.insert(rec)
    if status == "done":
        db.replace_tasks(rid, n["tasks"])
    return rid

meeting = note(1, 95, 1834, "reuniao", "Website relaunch: plan and owners",
    "The team agreed to relaunch the website on 17 March with the new product pages. Ana takes "
    "the copy, Rui the photos; the budget for ads is still open until the client answers.",
    ["website", "marketing", "launch"],
    tasks=[("Write the copy for the three product pages", "Ana", False, "next Friday"),
           ("Book the photographer for the product shoot", "Rui", True, "this week"),
           ("Send the ad budget proposal to the client", None, True, None)],
    decisions=["Relaunch date is 17 March", "Keep the current domain and hosting"],
    points=[("Mobile traffic is now two thirds of the visits", "Ana", True),
            ("The old blog posts stay online but leave the menu", None, True)],
    people=[("Ana", "explicit"), ("Rui", "explicit")],
    questions=["How much the client wants to spend on ads in the first month"],
    transcript="Good morning everyone. So, the relaunch. Ana, can you take the copy for the product pages? "
               "Sure, I'll have it by next Friday. Rui, photos? Yes, I'll book the photographer this week. ...")
note(2, 240, 412, "chamada", "Call with the printer about the brochure",
    "The printer can deliver 500 brochures by Thursday if the final PDF arrives by Monday noon; matte paper "
    "costs 8% more.", ["print", "brochure"],
    tasks=[("Send the final brochure PDF to the printer", None, True, "Monday noon")],
    decisions=["Matte paper"])
note(3, 60 * 26, 74, "ideia", "Reuse the kitchen shelf for the seed trays",
    "Idea: move the old kitchen shelf to the balcony and use it for the seed trays in spring.",
    ["home", "garden"])
note(4, 60 * 30, 51, "lista", "Groceries for the weekend",
    "Bread, eggs, tomatoes, rice, coffee and something for Sunday's dessert.", ["shopping"],
    tasks=[("Buy coffee", None, True, None)])
note(5, 3, 128, "nota", "", "", [], status="summarizing", transcript="Remember to call the bank tomorrow about the card.")
db.device_seen("gravador-a1b2c3", firmware="0.7.0", battery_mv=3990, rssi=-61, pending=0, ip="192.168.1.50")

c = TestClient(app, base_url="http://192.168.1.10:8000", headers={"Accept-Language": "en-GB"})
auth = ("x", "demo-password")
# name: (path, window size, crop height)
SHOTS = {"dashboard": ("/", "1100,760", 735), "note": (f"/notes/{meeting}", "1100,1150", 1130),
         "settings": ("/settings", "1100,1900", 1860)}
browser = os.environ.get("BROWSER") or next(
    (b for b in ("chromium", "google-chrome", "google-chrome-stable", "brave", "brave-browser") if shutil.which(b)), None)
if not browser:
    sys.exit("no Chromium-based browser found: set BROWSER")
for name, (path, size, height) in SHOTS.items():
    html = c.get(path, auth=auth).text.replace(str(work / "data" / "notes"), "/data/notes")
    page, png = work / f"{name}.html", work / f"{name}.png"
    page.write_text(html, encoding="utf-8")
    cmd = [browser, "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
           "--lang=en-US", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
           f"--user-data-dir={work / 'profile'}", f"--window-size={size}", f"--screenshot={png}", page.as_uri()]
    for attempt in (1, 2):  # a fresh browser profile sometimes hangs on its first start
        try:  # output to /dev/null: helper processes would keep a pipe open
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        except subprocess.TimeoutExpired:
            pass
        if png.exists():
            break
    else:
        sys.exit(f"the browser did not take the {name} screenshot")
    subprocess.run(["magick", str(png), "-crop", f"1100x{height}+0+0", "+repage", "+dither", "-colors", "128",
                    "-define", "png:compression-level=9", "-strip", str(IMAGES / f"{name}.png")], check=True)
    print(f"wrote docs/images/{name}.png")
shutil.rmtree(work, ignore_errors=True)
