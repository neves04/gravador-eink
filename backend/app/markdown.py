"""Markdown export: one file per note under NOTES_DIR/YYYY/MM/, with YAML front matter,
readable as-is and in Obsidian. The database stays the source of truth; files are
rewritten whenever a note changes and removed when it is deleted."""
import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import i18n

# Kind ids are stored in the database (Portuguese for historical reasons); labels are
# English source strings, translated with i18n.
KIND_LABEL = {"nota": "Note", "reuniao": "Meeting", "chamada": "Call", "ideia": "Idea",
              "lista": "List", "outro": "Other"}

MD = {  # Markdown file texts per summary language
    "en": {"note": "Note {id}", "summary": "Summary", "participants": "Participants",
           "probable": "probable", "decisions": "Decisions", "tasks": "Tasks", "due": "due",
           "key_points": "Key points", "open": "Open questions", "transcript": "Transcript",
           "untranscribed": "(not transcribed yet)",
           "footer": "Summary generated automatically from the transcript; who said what is "
                     "deduced from the content and may be wrong."},
    "pt": {"note": "Nota {id}", "summary": "Resumo", "participants": "Participantes",
           "probable": "provável", "decisions": "Decisões", "tasks": "Tarefas", "due": "prazo",
           "key_points": "Pontos principais", "open": "Em aberto", "transcript": "Transcrição",
           "untranscribed": "(ainda não transcrita)",
           "footer": "Resumo gerado automaticamente a partir da transcrição; quem disse o "
                     "quê é deduzido do conteúdo e pode estar errado."},
}


def local_time(rec: dict, tz: str) -> datetime:
    ts = rec.get("recorded_at") or rec["received_at"]
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(ZoneInfo(tz))


def slug(text: str, max_len: int = 60) -> str:
    """File-name-safe title that keeps accents (Obsidian shows the file name)."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]', "", text)
    text = " ".join(text.split()).strip(" .")
    return text[:max_len].rstrip(" .") or "nota"


def _yaml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # a JSON string is a valid YAML scalar


def render(rec: dict, tz: str, tasks_done: set[str] | None = None, lang: str = "pt") -> str:
    t_ = MD.get(lang, MD["en"])
    _ = i18n.translator(lang)
    note = json.loads(rec["note_json"]) if rec.get("note_json") else None
    when = local_time(rec, tz)
    title = (note or {}).get("title") or t_["note"].format(id=rec["id"])
    tasks_done = tasks_done or set()
    fm = [
        "---",
        f"id: {_yaml_str(rec['id'])}",
        f"date: {when.isoformat(timespec='seconds')}",
        f"duration_s: {round(rec.get('duration_s') or 0)}",
    ]
    if note:
        fm.append(f"kind: {note['kind']}")
        if note["tags"]:
            fm.append("tags: [" + ", ".join(_yaml_str(t) for t in note["tags"]) + "]")
        if note["participants"]:
            fm.append("participants: [" + ", ".join(_yaml_str(p["name"]) for p in note["participants"]) + "]")
    fm.append(f"source: {_yaml_str(rec.get('device_id') or 'gravador')}")
    if rec.get("source_name"):
        fm.append(f"file: {_yaml_str(rec['source_name'])}")
    fm += ["---", ""]

    out = fm + [f"# {title}", ""]
    meta = f"{_(KIND_LABEL.get((note or {}).get('kind'), 'Note'))} · {when:%d/%m/%Y %H:%M} · "
    dur = round(rec.get("duration_s") or 0)
    meta += f"{dur // 60} min {dur % 60:02d} s" if dur >= 60 else f"{dur} s"
    out += [f"*{meta}*", ""]

    if note:
        prob = f" ({t_['probable']})"
        out += [f"## {t_['summary']}", "", note["summary"], ""]
        if note["participants"]:
            names = [p["name"] + (prob if p["evidence"] == "inferred" else "")
                     for p in note["participants"]]
            out += [f"**{t_['participants']}:** " + ", ".join(names), ""]
        if note["decisions"]:
            out += [f"## {t_['decisions']}", ""] + [f"- {d}" for d in note["decisions"]] + [""]
        if note["tasks"]:
            out += [f"## {t_['tasks']}", ""]
            for t in note["tasks"]:
                box = "x" if t["text"] in tasks_done else " "
                extra = []
                if t.get("owner"):
                    extra.append(t["owner"] + (prob if t.get("owner_inferred") else ""))
                if t.get("due"):
                    extra.append(f"{t_['due']}: {t['due']}")
                out.append(f"- [{box}] {t['text']}" + (f" — {', '.join(extra)}" if extra else ""))
            out.append("")
        if note["key_points"]:
            out += [f"## {t_['key_points']}", ""]
            for k in note["key_points"]:
                who = ""
                if k.get("speaker"):
                    who = f"**{k['speaker']}{prob if k.get('speaker_inferred') else ''}:** "
                out.append(f"- {who}{k['text']}")
            out.append("")
        if note["open_questions"]:
            out += [f"## {t_['open']}", ""] + [f"- {q}" for q in note["open_questions"]] + [""]
    out += [f"## {t_['transcript']}", "", rec.get("transcript") or f"*{t_['untranscribed']}*", ""]
    if note:
        out += ["---", f"*{t_['footer']}*", ""]
    return "\n".join(out)


def path_for(rec: dict, tz: str) -> str:
    """Relative path, e.g. 2026/12/2026-12-15 1842 Definição da data.md"""
    note = json.loads(rec["note_json"]) if rec.get("note_json") else {}
    when = local_time(rec, tz)
    name = f"{when:%Y-%m-%d %H%M} {slug(note.get('title') or rec['id'])}.md"
    return f"{when:%Y}/{when:%m}/{name}"


def _inside(notes_dir: Path, rel: str) -> Path | None:
    p = (notes_dir / rel).resolve()
    return p if notes_dir.resolve() in p.parents else None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def edited_elsewhere(notes_dir: Path, rel: str | None, sha: str | None) -> bool:
    """True if the file written earlier was changed, moved or deleted by someone else
    (an editor such as Obsidian, or a notes app reading the same folder). Files
    written before the checksum was kept count as ours."""
    if not rel or not sha:
        return False
    p = _inside(notes_dir, rel)
    if p is None or not p.is_file():
        return True
    return _sha(p.read_bytes()) != sha


def write(notes_dir: Path, rec: dict, tz: str, tasks_done: set[str] | None = None,
          lang: str = "pt") -> tuple[str, str] | None:
    """Writes the file atomically; removes the previous file if the name changed.
    Returns the new relative path and the file's SHA-256, or None when the previous
    file was edited elsewhere: from then on the file belongs to whoever edited it."""
    old = rec.get("md_path")
    if edited_elsewhere(notes_dir, old, rec.get("md_sha256")):
        return None
    rel = path_for(rec, tz)
    dest = notes_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = render(rec, tz, tasks_done, lang).encode("utf-8")
    tmp = dest.with_suffix(".md.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    if old and old != rel:
        remove(notes_dir, old)
    return rel, _sha(data)


def remove(notes_dir: Path, rel: str | None, sha: str | None = None):
    """Deletes a note's file, unless it was edited elsewhere (sha given and different)."""
    if not rel or edited_elsewhere(notes_dir, rel, sha):
        return
    p = _inside(notes_dir, rel)
    if p is not None:
        p.unlink(missing_ok=True)
