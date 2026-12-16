"""Markdown export: one file per note under NOTES_DIR/YYYY/MM/, with YAML front matter,
readable as-is and in Obsidian. The database stays the source of truth; files are
rewritten whenever a note changes and removed when it is deleted."""
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

KIND_LABEL = {"nota": "Nota", "reuniao": "Reunião", "chamada": "Chamada", "ideia": "Ideia",
              "lista": "Lista", "outro": "Outro"}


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


def render(rec: dict, tz: str, tasks_done: set[str] | None = None) -> str:
    note = json.loads(rec["note_json"]) if rec.get("note_json") else None
    when = local_time(rec, tz)
    title = (note or {}).get("title") or f"Nota {rec['id']}"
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
    fm += [f"source: {_yaml_str(rec.get('device_id') or 'gravador')}", "---", ""]

    out = fm + [f"# {title}", ""]
    meta = f"{KIND_LABEL.get((note or {}).get('kind'), 'Nota')} · {when:%d/%m/%Y %H:%M} · "
    dur = round(rec.get("duration_s") or 0)
    meta += f"{dur // 60} min {dur % 60:02d} s" if dur >= 60 else f"{dur} s"
    out += [f"*{meta}*", ""]

    if note:
        out += ["## Resumo", "", note["summary"], ""]
        if note["participants"]:
            names = [p["name"] + (" (provável)" if p["evidence"] == "inferred" else "")
                     for p in note["participants"]]
            out += ["**Participantes:** " + ", ".join(names), ""]
        if note["decisions"]:
            out += ["## Decisões", ""] + [f"- {d}" for d in note["decisions"]] + [""]
        if note["tasks"]:
            out += ["## Tarefas", ""]
            for t in note["tasks"]:
                box = "x" if t["text"] in tasks_done else " "
                extra = []
                if t.get("owner"):
                    extra.append(t["owner"] + (" (provável)" if t.get("owner_inferred") else ""))
                if t.get("due"):
                    extra.append(f"prazo: {t['due']}")
                out.append(f"- [{box}] {t['text']}" + (f" — {', '.join(extra)}" if extra else ""))
            out.append("")
        if note["key_points"]:
            out += ["## Pontos principais", ""]
            for k in note["key_points"]:
                who = ""
                if k.get("speaker"):
                    who = f"**{k['speaker']}{' (provável)' if k.get('speaker_inferred') else ''}:** "
                out.append(f"- {who}{k['text']}")
            out.append("")
        if note["open_questions"]:
            out += ["## Em aberto", ""] + [f"- {q}" for q in note["open_questions"]] + [""]
    out += ["## Transcrição", "", rec.get("transcript") or "*(ainda não transcrita)*", ""]
    if note:
        out += ["---", "*Resumo gerado automaticamente a partir da transcrição; quem disse o "
                "quê é deduzido do conteúdo e pode estar errado.*", ""]
    return "\n".join(out)


def path_for(rec: dict, tz: str) -> str:
    """Relative path, e.g. 2026/12/2026-12-15 1842 Definição da data.md"""
    note = json.loads(rec["note_json"]) if rec.get("note_json") else {}
    when = local_time(rec, tz)
    name = f"{when:%Y-%m-%d %H%M} {slug(note.get('title') or rec['id'])}.md"
    return f"{when:%Y}/{when:%m}/{name}"


def write(notes_dir: Path, rec: dict, tz: str, tasks_done: set[str] | None = None) -> str:
    """Writes the file atomically; removes the previous file if the name changed.
    Returns the new relative path."""
    rel = path_for(rec, tz)
    dest = notes_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".md.tmp")
    tmp.write_text(render(rec, tz, tasks_done), encoding="utf-8")
    os.replace(tmp, dest)
    old = rec.get("md_path")
    if old and old != rel:
        remove(notes_dir, old)
    return rel


def remove(notes_dir: Path, rel: str | None):
    if not rel:
        return
    p = (notes_dir / rel).resolve()
    if notes_dir.resolve() in p.parents:
        p.unlink(missing_ok=True)
