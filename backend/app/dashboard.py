"""Web dashboard (pt-PT): list and search notes, read summary and transcript, listen,
tick off tasks, re-run a stage, delete. Server-rendered HTML, no JavaScript build.

Login: HTTP Basic with DASHBOARD_PASSWORD (any user name). State-changing requests are
POST forms and must come from this same site (Origin/Referer check), since browsers
send Basic credentials along with cross-site requests too."""
import base64
import hmac
import html
import json
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse

from . import markdown
from .db import DB
from .llm import KINDS
from .ops import Busy, NoteOps

STATUS_LABEL = {"queued": "na fila", "transcribing": "a transcrever", "transcribed": "transcrita",
                "summarizing": "a resumir", "done": "pronta", "error": "erro"}
KIND_LABEL = markdown.KIND_LABEL

CSS = """
:root{--fg:#1d1d1f;--mut:#6e6e73;--line:#e3e3e8;--bg:#fafafa;--card:#fff;--acc:#0b57d0;--warn:#b3261e}
@media(prefers-color-scheme:dark){:root{--fg:#ececf1;--mut:#9a9aa3;--line:#33333a;--bg:#16161a;
 --card:#1f1f24;--acc:#8ab4f8;--warn:#f2b8b5}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,sans-serif;color:var(--fg);background:var(--bg)}
header{display:flex;gap:1.2em;align-items:center;padding:.8em 1.5em;border-bottom:1px solid var(--line);
 background:var(--card);position:sticky;top:0}
header b{font-size:1.1em}header a{color:var(--fg);text-decoration:none}header a.on{color:var(--acc);font-weight:600}
main{max-width:920px;margin:0 auto;padding:1.2em 1.5em 4em}
a{color:var(--acc)}h1{font-size:1.5em;margin:.2em 0}h2{font-size:1.1em;margin:1.6em 0 .4em}
.mut{color:var(--mut)}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;
 padding:.9em 1.1em;margin:.6em 0}.card h3{margin:0 0 .2em;font-size:1.05em}.card h3 a{color:var(--fg);text-decoration:none}
.row{display:flex;gap:.5em;flex-wrap:wrap;align-items:center}
.pill{font-size:.78em;border:1px solid var(--line);border-radius:99px;padding:.05em .6em;color:var(--mut);text-decoration:none}
.pill.err{color:var(--warn);border-color:var(--warn)}
form.search{display:flex;gap:.5em;margin:.4em 0 1em}input[type=search],select{font:inherit;padding:.45em .6em;
 border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg)}input[type=search]{flex:1}
button{font:inherit;padding:.4em .9em;border-radius:8px;border:1px solid var(--line);background:var(--card);
 color:var(--fg);cursor:pointer}button.danger{color:var(--warn);border-color:var(--warn)}
ul.tasks{list-style:none;padding:0}ul.tasks li{display:flex;gap:.6em;align-items:baseline;padding:.25em 0}
ul.tasks li.done span{text-decoration:line-through;color:var(--mut)}ul.tasks form{display:inline}
ul.tasks button{padding:0 .35em;line-height:1.3}
.transcript{white-space:pre-wrap;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:1em}
audio{width:100%;margin:.6em 0}.actions{display:flex;gap:.5em;flex-wrap:wrap;margin-top:2em}
.counts{margin-left:auto;font-size:.85em}
"""


def esc(v) -> str:
    return html.escape("" if v is None else str(v))


def make_router(db: DB, s, worker, ops: NoteOps) -> APIRouter:
    r = APIRouter()
    password = s.dashboard_password or s.device_token

    def authorized(request: Request) -> bool:
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Basic "):
            return False
        try:
            _, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
        except Exception:  # noqa: BLE001
            return False
        return hmac.compare_digest(pw.encode(), password.encode())

    def deny():
        return HTMLResponse("Autenticação necessária", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="gravador", charset="UTF-8"'})

    def same_site(request: Request) -> bool:
        src = request.headers.get("origin") or request.headers.get("referer")
        return bool(src) and urlparse(src).netloc == request.headers.get("host")

    def page(title: str, body: str, on: str = "") -> HTMLResponse:
        c = db.counts()
        busy = sum(c.get(k, 0) for k in ("queued", "transcribing", "transcribed", "summarizing"))
        busy_txt = f"{busy} em processamento" if busy else ""
        err_txt = f" · {c['error']} com erro" if c.get("error") else ""
        nav = "".join(f'<a href="{href}" class="{"on" if on == key else ""}">{label}</a>'
                      for key, href, label in (("notes", "/", "Notas"), ("tasks", "/tasks", "Tarefas")))
        return HTMLResponse(
            f"<!doctype html><html lang=pt-PT><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{esc(title)} · gravador</title><style>{CSS}</style>"
            f"<header><b>🎙 gravador</b>{nav}<span class='counts mut'>{busy_txt}{err_txt}</span></header>"
            f"<main>{body}</main></html>")

    def when(rec) -> str:
        return f"{markdown.local_time(rec, s.timezone):%d/%m/%Y %H:%M}"

    def duration(rec) -> str:
        d = round(rec.get("duration_s") or 0)
        return f"{d // 60} min {d % 60:02d} s" if d >= 60 else f"{d} s"

    @r.get("/", response_class=HTMLResponse)
    def notes(request: Request, q: str = "", kind: str = "", tag: str = ""):
        if not authorized(request):
            return deny()
        rows = db.list(200, 0, q.strip(), kind if kind in KINDS else "", tag.strip())
        opts = "".join(f'<option value="{k}" {"selected" if k == kind else ""}>{KIND_LABEL[k]}</option>'
                       for k in KINDS)
        body = [f"<form class=search><input type=search name=q value='{esc(q)}' "
                f"placeholder='Pesquisar títulos, resumos e transcrições'>"
                f"<select name=kind onchange='this.form.submit()'><option value=''>Todos</option>{opts}</select>"
                f"{f'<input type=hidden name=tag value={esc(tag)!r}>' if tag else ''}<button>Pesquisar</button></form>"]
        if tag:
            body.append(f"<p>Etiqueta <b>#{esc(tag)}</b> · <a href='/'>limpar</a></p>")
        if not rows:
            body.append("<p class=mut>Sem notas" + (" para esta pesquisa." if q or kind or tag else
                        " ainda. Grava uma no aparelho e ela aparece aqui depois de enviada.") + "</p>")
        for rec in rows:
            note = json.loads(rec["note_json"]) if rec.get("note_json") else None
            title = rec.get("title") or ("Nota sem título" if rec["status"] in ("done", "error")
                                         else "A processar…")
            pills = [f"<span class=pill>{KIND_LABEL.get(rec.get('kind'), 'Nota')}</span>"] if note else []
            if rec["status"] != "done":
                cls = "pill err" if rec["status"] == "error" else "pill"
                pills.append(f"<span class='{cls}'>{STATUS_LABEL.get(rec['status'], rec['status'])}</span>")
            if note:
                pills += [f"<a class=pill href='/?{urlencode({'tag': t})}'>#{esc(t)}</a>" for t in note["tags"]]
                n_tasks = len(note["tasks"])
                if n_tasks:
                    pills.append(f"<span class=pill>{n_tasks} tarefa{'s' if n_tasks > 1 else ''}</span>")
            text = note["summary"] if note else (rec.get("transcript") or "")
            if len(text) > 260:
                text = text[:260].rsplit(" ", 1)[0] + "…"
            body.append(
                f"<div class=card><h3><a href='/notes/{esc(rec['id'])}'>{esc(title)}</a></h3>"
                f"<div class='row mut'><span>{when(rec)} · {duration(rec)}</span>{''.join(pills)}</div>"
                f"<p style='margin:.4em 0 0'>{esc(text)}</p></div>")
        return page("Notas", "".join(body), "notes")

    def tasks_list(tasks, show_note: bool) -> str:
        items = []
        for t in tasks:
            extra = [esc(t["owner"]) + (" (provável)" if t.get("owner_inferred") else "")] if t.get("owner") else []
            if t.get("due"):
                extra.append(f"prazo: {esc(t['due'])}")
            src = (f" <a class=mut href='/notes/{esc(t['rec_id'])}'>{esc(t.get('title') or t['rec_id'])}</a>"
                   if show_note else "")
            mark = "✓" if t["done"] else "&nbsp;&nbsp;"
            items.append(
                f"<li class={'done' if t['done'] else ''}><form method=post action='/tasks/{t['id']}/toggle'>"
                f"<button title='Marcar como {'por fazer' if t['done'] else 'feita'}'>{mark}</button></form>"
                f"<span>{esc(t['text'])}</span>"
                f"<small class=mut>{' · '.join(extra)}</small>{src}</li>")
        return "<ul class=tasks>" + "".join(items) + "</ul>"

    @r.get("/tasks", response_class=HTMLResponse)
    def tasks(request: Request, all: int = 0):
        if not authorized(request):
            return deny()
        rows = db.tasks(open_only=not all, limit=500)
        toggle = ("<a href='/tasks'>só por fazer</a>" if all else "<a href='/tasks?all=1'>mostrar feitas</a>")
        body = f"<div class=row><h1>Tarefas</h1><span class=mut style='margin-left:auto'>{toggle}</span></div>"
        body += tasks_list(rows, True) if rows else "<p class=mut>Nenhuma tarefa por fazer.</p>"
        return page("Tarefas", body, "tasks")

    @r.get("/notes/{rec_id}", response_class=HTMLResponse)
    def note_page(request: Request, rec_id: str):
        if not authorized(request):
            return deny()
        rec = db.get(rec_id)
        if not rec:
            return page("Não encontrada", "<p>Esta nota não existe (foi apagada?). <a href='/'>Voltar</a></p>")
        note = json.loads(rec["note_json"]) if rec.get("note_json") else None
        title = rec.get("title") or f"Nota {rec_id}"
        b = [f"<p><a href='/'>← Notas</a></p><h1>{esc(title)}</h1>",
             f"<div class='row mut'><span>{when(rec)} · {duration(rec)} · "
             f"{KIND_LABEL.get(rec.get('kind'), 'Nota')}</span>"]
        if rec["status"] != "done":
            cls = "pill err" if rec["status"] == "error" else "pill"
            b.append(f"<span class='{cls}'>{STATUS_LABEL.get(rec['status'], rec['status'])}</span>")
        if note:
            b += [f"<a class=pill href='/?{urlencode({'tag': t})}'>#{esc(t)}</a>" for t in note["tags"]]
        b.append("</div>")
        if rec.get("error"):
            b.append(f"<p class=mut>Último erro: {esc(rec['error'])}</p>")
        b.append(f"<audio controls preload=none src='/notes/{esc(rec_id)}/audio'></audio>")
        if note:
            b.append(f"<h2>Resumo</h2><p>{esc(note['summary'])}</p>")
            if note["participants"]:
                names = [esc(p["name"]) + (" <span class=mut>(provável)</span>" if p["evidence"] == "inferred" else "")
                         for p in note["participants"]]
                b.append(f"<p><b>Participantes:</b> {', '.join(names)}</p>")
            if note["decisions"]:
                b.append("<h2>Decisões</h2><ul>" + "".join(f"<li>{esc(d)}</li>" for d in note["decisions"]) + "</ul>")
            ts = db.tasks(open_only=False, rec_id=rec_id)
            if ts:
                b.append("<h2>Tarefas</h2>" + tasks_list(ts, False))
            if note["key_points"]:
                pts = []
                for k in note["key_points"]:
                    who = ""
                    if k.get("speaker"):
                        who = f"<b>{esc(k['speaker'])}</b>{' <span class=mut>(provável)</span>' if k.get('speaker_inferred') else ''}: "
                    pts.append(f"<li>{who}{esc(k['text'])}</li>")
                b.append("<h2>Pontos principais</h2><ul>" + "".join(pts) + "</ul>")
            if note["open_questions"]:
                b.append("<h2>Em aberto</h2><ul>" + "".join(f"<li>{esc(q)}</li>" for q in note["open_questions"]) + "</ul>")
            b.append("<p class=mut><small>Resumo automático. Quem disse o quê é deduzido do conteúdo "
                     "e pode estar errado.</small></p>")
        b.append("<h2>Transcrição</h2><div class=transcript>"
                 f"{esc(rec.get('transcript') or 'Ainda não transcrita.')}</div>")
        busy = rec["status"] in ("transcribing", "summarizing")
        acts = []
        if not busy:
            if rec.get("transcript") is not None:
                acts.append(f"<form method=post action='/notes/{esc(rec_id)}/redo'><input type=hidden name=stage value=summary>"
                            "<button>Refazer resumo</button></form>")
            acts.append(f"<form method=post action='/notes/{esc(rec_id)}/redo'><input type=hidden name=stage value=transcript>"
                        "<button>Transcrever de novo</button></form>")
        if rec.get("md_path"):
            acts.append(f"<a href='/notes/{esc(rec_id)}.md'><button>Markdown</button></a>")
        if not busy:
            acts.append(f"<form method=post action='/notes/{esc(rec_id)}/delete' "
                        "onsubmit=\"return confirm('Apagar esta nota, o áudio e as tarefas? Não dá para desfazer.')\">"
                        "<button class=danger>Apagar</button></form>")
        b.append("<div class=actions>" + "".join(acts) + "</div>")
        return page(title, "".join(b), "notes")

    @r.get("/notes/{rec_id}/audio")
    def note_audio(request: Request, rec_id: str):
        if not authorized(request):
            return deny()
        if not db.get(rec_id):
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(s.audio_dir / f"{rec_id}.wav", media_type="audio/wav")

    @r.get("/notes/{rec_id}.md")
    def note_md(request: Request, rec_id: str):
        if not authorized(request):
            return deny()
        rec = db.get(rec_id)
        if not rec or not rec.get("md_path"):
            return PlainTextResponse("not found", status_code=404)
        p = s.notes_dir / rec["md_path"]
        return FileResponse(p, media_type="text/markdown; charset=utf-8", filename=p.name)

    def guard(request: Request):
        if not authorized(request):
            return deny()
        if not same_site(request):
            return PlainTextResponse("cross-site request refused", status_code=403)
        return None

    @r.post("/notes/{rec_id}/redo")
    def redo(request: Request, rec_id: str, stage: str = Form(...)):
        if (resp := guard(request)) is not None:
            return resp
        try:
            ops.redo(rec_id, stage)
        except Busy:
            pass  # the page shows it is being processed
        return RedirectResponse(f"/notes/{rec_id}", status_code=303)

    @r.post("/notes/{rec_id}/delete")
    def delete(request: Request, rec_id: str):
        if (resp := guard(request)) is not None:
            return resp
        try:
            ops.delete(rec_id)
        except Busy:
            return RedirectResponse(f"/notes/{rec_id}", status_code=303)
        return RedirectResponse("/", status_code=303)

    @r.post("/tasks/{task_id}/toggle")
    def toggle(request: Request, task_id: int):
        if (resp := guard(request)) is not None:
            return resp
        with db.conn() as c:
            t = c.execute("SELECT rec_id, done FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if t:
            db.set_task_done(task_id, not t["done"])
            worker.export(t["rec_id"])
        back = request.headers.get("referer") or "/tasks"
        return RedirectResponse(back if same_site(request) else "/tasks", status_code=303)
    return r
