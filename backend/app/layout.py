"""Page shell shared by the dashboard pages (no JavaScript build)."""
import html

from . import i18n

from fastapi.responses import HTMLResponse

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
.warn{color:var(--warn)}.ok{color:#1e7d32}@media(prefers-color-scheme:dark){.ok{color:#81c995}}
fieldset{border:1px solid var(--line);border-radius:10px;background:var(--card);margin:1em 0;padding:.6em 1.1em 1em}
legend{font-weight:600;padding:0 .3em}label{display:block;margin:.6em 0 .2em;font-size:.92em}
input[type=text],input[type=password],input[type=number],input[type=url],select.wide{font:inherit;width:100%;
 padding:.45em .6em;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--fg)}
input:disabled{opacity:.65}.hint{font-size:.85em;color:var(--mut);margin:.2em 0}
.btns{display:flex;gap:.5em;margin-top:.9em;flex-wrap:wrap}.result{margin:.6em 0 0;padding:.5em .8em;border-radius:8px;
 border:1px solid var(--line)}code.tok{word-break:break-all;font-size:.9em}
table.devs{border-collapse:collapse;width:100%;font-size:.92em}table.devs td,table.devs th{text-align:left;
 padding:.3em .4em;border-bottom:1px solid var(--line)}button.primary{background:var(--acc);color:var(--card);border-color:var(--acc)}
"""


def esc(v) -> str:
    return html.escape("" if v is None else str(v))



NAV = (("notes", "/", "Notes"), ("tasks", "/tasks", "Tasks"), ("upload", "/upload", "Upload"),
       ("settings", "/settings", "Settings"))


def page(db, title: str, body: str, on: str = "", nav: bool = True, status: int = 200,
         lang: str = i18n.DEFAULT) -> HTMLResponse:
    _ = i18n.translator(lang)
    links, info = "", ""
    if nav:
        c = db.counts()
        busy = sum(c.get(k, 0) for k in ("queued", "transcribing", "transcribed", "summarizing"))
        info = (_("{n} processing", n=busy) if busy else "") + \
            (_(" · {n} with errors", n=c["error"]) if c.get("error") else "")
        links = "".join(f'<a href="{href}" class="{"on" if on == key else ""}">{_(label)}</a>'
                        for key, href, label in NAV)
    return HTMLResponse(
        f"<!doctype html><html lang={i18n.HTML_LANG.get(lang, lang)}><meta charset=utf-8>"
        f"<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{esc(title)} · gravador</title><style>{CSS}</style>"
        f"<header><b>🎙 gravador</b>{links}<span class='counts mut'>{info}</span></header>"
        f"<main>{body}</main></html>", status_code=status)
