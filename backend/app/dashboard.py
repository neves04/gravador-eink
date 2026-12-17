"""Web dashboard: list and search notes, read summary and transcript, listen,
tick off tasks, re-run a stage, delete. Server-rendered HTML, no JavaScript build.

Login and same-site checks: see webauth.py."""
import json
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse

from . import layout, markdown
from .db import DB
from .llm import KINDS
from .ops import Busy, NoteOps
from .layout import esc
from .webauth import Auth

KIND_LABEL = markdown.KIND_LABEL  # English; translated with _()


def make_router(db: DB, s, rt, worker, ops: NoteOps) -> APIRouter:
    r = APIRouter()
    auth = Auth(rt)

    def page(request: Request, title: str, body: str, on: str = "") -> HTMLResponse:
        return layout.page(db, title, body, on, lang=auth.lang(request))

    def when(rec) -> str:
        return f"{markdown.local_time(rec, rt.timezone):%d/%m/%Y %H:%M}"

    def duration(_, rec) -> str:
        d = round(rec.get("duration_s") or 0)
        return _("{m} min {s} s", m=d // 60, s=f"{d % 60:02d}") if d >= 60 else _("{s} s", s=d)

    def kind_label(_, kind) -> str:
        return _(KIND_LABEL.get(kind, "Note"))

    @r.get("/", response_class=HTMLResponse)
    def notes(request: Request, q: str = "", kind: str = "", tag: str = ""):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        _ = auth.tr(request)
        rows = db.list(200, 0, q.strip(), kind if kind in KINDS else "", tag.strip())
        opts = "".join(f'<option value="{k}" {"selected" if k == kind else ""}>{kind_label(_, k)}</option>'
                       for k in KINDS)
        body = [f"<form class=search><input type=search name=q value='{esc(q)}' "
                f"placeholder='{_('Search titles, summaries and transcripts')}'>"
                f"<select name=kind onchange='this.form.submit()'><option value=''>{_('All')}</option>{opts}</select>"
                f"{f'<input type=hidden name=tag value={esc(tag)!r}>' if tag else ''}<button>{_('Search')}</button></form>"]
        if tag:
            body.append(f"<p>{_('Tag <b>#{tag}</b> · <a href=/>clear</a>', tag=esc(tag))}</p>")
        if not rows:
            body.append("<p class=mut>" + (_("No notes for this search.") if q or kind or tag else
                        _("No notes yet. Record one on the device and it shows up here once uploaded, or <a href=/upload>upload a file</a>.")) + "</p>")
        for rec in rows:
            note = json.loads(rec["note_json"]) if rec.get("note_json") else None
            title = rec.get("title") or rec.get("source_name") or (
                _("Untitled note") if rec["status"] in ("done", "error") else _("Processing…"))
            pills = [f"<span class=pill>{kind_label(_, rec.get('kind'))}</span>"] if note else []
            if rec["status"] != "done":
                cls = "pill err" if rec["status"] == "error" else "pill"
                pills.append(f"<span class='{cls}'>{_(rec['status'])}</span>")
            if note:
                pills += [f"<a class=pill href='/?{urlencode({'tag': t})}'>#{esc(t)}</a>" for t in note["tags"]]
                n_tasks = len(note["tasks"])
                if n_tasks:
                    pills.append(f"<span class=pill>{_('1 task') if n_tasks == 1 else _('{n} tasks', n=n_tasks)}</span>")
            text = note["summary"] if note else (rec.get("transcript") or "")
            if len(text) > 260:
                text = text[:260].rsplit(" ", 1)[0] + "…"
            body.append(
                f"<div class=card><h3><a href='/notes/{esc(rec['id'])}'>{esc(title)}</a></h3>"
                f"<div class='row mut'><span>{when(rec)} · {duration(_, rec)}</span>{''.join(pills)}</div>"
                f"<p style='margin:.4em 0 0'>{esc(text)}</p></div>")
        return page(request, _("Notes"), "".join(body), "notes")

    def tasks_list(_, tasks, show_note: bool) -> str:
        items = []
        for t in tasks:
            extra = []
            if t.get("owner"):
                extra.append(_("{owner} (probable)", owner=esc(t["owner"])) if t.get("owner_inferred")
                             else esc(t["owner"]))
            if t.get("due"):
                extra.append(_("due: {due}", due=esc(t["due"])))
            src = (f" <a class=mut href='/notes/{esc(t['rec_id'])}'>{esc(t.get('title') or t['rec_id'])}</a>"
                   if show_note else "")
            mark = "✓" if t["done"] else "&nbsp;&nbsp;"
            items.append(
                f"<li class={'done' if t['done'] else ''}><form method=post action='/tasks/{t['id']}/toggle'>"
                f"<button title='{_('Mark as to do') if t['done'] else _('Mark as done')}'>{mark}</button></form>"
                f"<span>{esc(t['text'])}</span>"
                f"<small class=mut>{' · '.join(extra)}</small>{src}</li>")
        return "<ul class=tasks>" + "".join(items) + "</ul>"

    @r.get("/tasks", response_class=HTMLResponse)
    def tasks(request: Request, all: int = 0):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        _ = auth.tr(request)
        rows = db.tasks(open_only=not all, limit=500)
        toggle = (f"<a href='/tasks'>{_('open only')}</a>" if all else f"<a href='/tasks?all=1'>{_('show done')}</a>")
        body = f"<div class=row><h1>{_('Tasks')}</h1><span class=mut style='margin-left:auto'>{toggle}</span></div>"
        body += tasks_list(_, rows, True) if rows else f"<p class=mut>{_('No open tasks.')}</p>"
        return page(request, _("Tasks"), body, "tasks")

    # Before /notes/{rec_id}, which would otherwise take "<id>.md" as a note id.
    @r.get("/notes/{rec_id}.md")
    def note_md(request: Request, rec_id: str):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        rec = db.get(rec_id)
        if not rec or not rec.get("md_path"):
            return PlainTextResponse("not found", status_code=404)
        p = s.notes_dir / rec["md_path"]
        if not p.is_file():  # moved or deleted in the notes folder
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(p, media_type="text/markdown; charset=utf-8", filename=p.name)

    @r.get("/notes/{rec_id}", response_class=HTMLResponse)
    def note_page(request: Request, rec_id: str):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        _ = auth.tr(request)
        rec = db.get(rec_id)
        if not rec:
            return page(request, _("Not found"),
                        f"<p>{_('This note does not exist (deleted?). <a href=/>Back</a>')}</p>")
        note = json.loads(rec["note_json"]) if rec.get("note_json") else None
        title = rec.get("title") or _("Note {id}", id=rec_id)
        prob = f" <span class=mut>{_('(probable)')}</span>"
        b = [f"<p><a href='/'>← {_('Notes')}</a></p><h1>{esc(title)}</h1>",
             f"<div class='row mut'><span>{when(rec)} · {duration(_, rec)} · "
             f"{kind_label(_, rec.get('kind'))}</span>"]
        if rec.get("source_name"):
            b.append(f"<span class=pill title='{_('Uploaded file')}'>{esc(rec['source_name'])}</span>")
        if rec["status"] != "done":
            cls = "pill err" if rec["status"] == "error" else "pill"
            b.append(f"<span class='{cls}'>{_(rec['status'])}</span>")
        if note:
            b += [f"<a class=pill href='/?{urlencode({'tag': t})}'>#{esc(t)}</a>" for t in note["tags"]]
        b.append("</div>")
        if rec.get("error"):
            b.append(f"<p class=mut>{_('Last error: {error}', error=esc(rec['error']))}</p>")
        b.append(f"<audio controls preload=none src='/notes/{esc(rec_id)}/audio'></audio>")
        if note:
            b.append(f"<h2>{_('Summary')}</h2><p>{esc(note['summary'])}</p>")
            if note["participants"]:
                names = [esc(p["name"]) + (prob if p["evidence"] == "inferred" else "")
                         for p in note["participants"]]
                b.append(f"<p><b>{_('Participants:')}</b> {', '.join(names)}</p>")
            if note["decisions"]:
                b.append(f"<h2>{_('Decisions')}</h2><ul>" + "".join(f"<li>{esc(d)}</li>" for d in note["decisions"]) + "</ul>")
            ts = db.tasks(open_only=False, rec_id=rec_id)
            if ts:
                b.append(f"<h2>{_('Tasks')}</h2>" + tasks_list(_, ts, False))
            if note["key_points"]:
                pts = []
                for k in note["key_points"]:
                    who = ""
                    if k.get("speaker"):
                        who = f"<b>{esc(k['speaker'])}</b>{prob if k.get('speaker_inferred') else ''}: "
                    pts.append(f"<li>{who}{esc(k['text'])}</li>")
                b.append(f"<h2>{_('Key points')}</h2><ul>" + "".join(pts) + "</ul>")
            if note["open_questions"]:
                b.append(f"<h2>{_('Open questions')}</h2><ul>" + "".join(f"<li>{esc(q)}</li>" for q in note["open_questions"]) + "</ul>")
            b.append(f"<p class=mut><small>{_('Automatic summary. Who said what is deduced from the content and may be wrong.')}</small></p>")
        b.append(f"<h2>{_('Transcript')}</h2><div class=transcript>"
                 f"{esc(rec.get('transcript') or _('Not transcribed yet.'))}</div>")
        busy = rec["status"] in ("transcribing", "summarizing")
        acts = []
        if not busy:
            if rec.get("transcript") is not None:
                acts.append(f"<form method=post action='/notes/{esc(rec_id)}/redo'><input type=hidden name=stage value=summary>"
                            f"<button>{_('Redo summary')}</button></form>")
            acts.append(f"<form method=post action='/notes/{esc(rec_id)}/redo'><input type=hidden name=stage value=transcript>"
                        f"<button>{_('Transcribe again')}</button></form>")
        md_file = s.notes_dir / rec["md_path"] if rec.get("md_path") else None
        if md_file and md_file.is_file():
            acts.append(f"<a href='/notes/{esc(rec_id)}.md'><button>Markdown</button></a>")
        if markdown.edited_elsewhere(s.notes_dir, rec.get("md_path"), rec.get("md_sha256")):
            b.append(f"<p class=mut><small>{_('The Markdown file was changed outside the dashboard, so it is no longer updated from here.')}</small></p>")
        if not busy:
            confirm = esc(_("Delete this note, its audio and tasks? This cannot be undone.")).replace("&#x27;", "\\'")
            acts.append(f"<form method=post action='/notes/{esc(rec_id)}/delete' "
                        f"onsubmit=\"return confirm('{confirm}')\">"
                        f"<button class=danger>{_('Delete')}</button></form>")
        b.append("<div class=actions>" + "".join(acts) + "</div>")
        return page(request, title, "".join(b), "notes")

    @r.get("/notes/{rec_id}/audio")
    def note_audio(request: Request, rec_id: str):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        if not db.get(rec_id):
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(s.audio_dir / f"{rec_id}.wav", media_type="audio/wav")

    @r.post("/notes/{rec_id}/redo")
    def redo(request: Request, rec_id: str, stage: str = Form(...)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        try:
            ops.redo(rec_id, stage)
        except Busy:
            pass  # the page shows it is being processed
        return RedirectResponse(f"/notes/{rec_id}", status_code=303)

    @r.post("/notes/{rec_id}/delete")
    def delete(request: Request, rec_id: str):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        try:
            ops.delete(rec_id)
        except Busy:
            return RedirectResponse(f"/notes/{rec_id}", status_code=303)
        return RedirectResponse("/", status_code=303)

    @r.post("/tasks/{task_id}/toggle")
    def toggle(request: Request, task_id: int):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        with db.conn() as c:
            t = c.execute("SELECT rec_id, done FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if t:
            db.set_task_done(task_id, not t["done"])
            worker.export(t["rec_id"])
        back = request.headers.get("referer") or "/tasks"
        return RedirectResponse(back if auth.same_site(request) else "/tasks", status_code=303)
    return r
