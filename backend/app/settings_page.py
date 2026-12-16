"""First-run setup and the settings page (translated: see i18n.py).

/setup     only while no dashboard password exists; protected by a one-time code that
           the server prints in its log, so nobody else on the network can claim it.
/settings  external services (Whisper, Ollama) with connection tests, time zone,
           recorders (token, how to connect, last report), firmware for OTA updates,
           dashboard password. Values set in the environment are shown locked.
"""
import hmac
import logging
import secrets
import zoneinfo
from urllib.parse import urlsplit
from datetime import datetime, timezone

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from . import checks, firmware, i18n, layout
from .layout import esc
from .runtime import FIELDS
from .webauth import Auth

log = logging.getLogger("settings")
MAX_SETUP_TRIES = 10


def make_settings_router(db, s, rt, worker) -> APIRouter:
    r = APIRouter()
    auth = Auth(rt)
    tries = {"n": 0}

    # --- first run ---------------------------------------------------------------

    def setup_form(request: Request, msg: str = "", status: int = 200) -> HTMLResponse:
        _ = auth.tr(request)
        body = (
            f"<h1>{_('First-time setup')}</h1>"
            f"<p>{_('Welcome. Choose the dashboard password. To prove you installed the server, enter the code shown in the server’s log:')}</p>"
            "<pre class=card>docker compose logs gravador | grep setup</pre>"
            + (f"<p class='result warn'>{esc(_(msg))}</p>" if msg else "")
            + f"<form method=post><fieldset><legend>{_('Dashboard access')}</legend>"
            f"<label>{_('Code from the log')}<input type=text name=code autocomplete=off required "
            "placeholder='0000-0000'></label>"
            f"<label>{_('New password (at least 8 characters)')}<input type=password name=pw1 "
            "autocomplete=new-password required minlength=8></label>"
            f"<label>{_('Repeat the password')}<input type=password name=pw2 autocomplete=new-password required></label>"
            f"<p class=hint>{_('When you open the dashboard the browser asks for a user name and password: any user name works.')}</p>"
            f"<div class=btns><button class=primary>{_('Save and continue')}</button></div>"
            "</fieldset></form>")
        return layout.page(db, _("First-time setup"), body, nav=False, status=status, lang=auth.lang(request))

    @r.get("/setup", response_class=HTMLResponse)
    def setup_page(request: Request):
        if rt.has_password():
            return RedirectResponse("/settings", status_code=303)
        return setup_form(request)

    @r.post("/setup", response_class=HTMLResponse)
    def setup_save(request: Request, code: str = Form(""), pw1: str = Form(""), pw2: str = Form("")):
        if rt.has_password():
            return RedirectResponse("/settings", status_code=303)
        if not auth.same_site(request):
            return setup_form(request, "Request refused (different origin).", 403)
        if not rt.setup_code or not hmac.compare_digest(code.strip().encode(), rt.setup_code.encode()):
            tries["n"] += 1
            if tries["n"] >= MAX_SETUP_TRIES:  # guessing: issue a new code
                rt.setup_code = f"{secrets.randbelow(10**4):04d}-{secrets.randbelow(10**4):04d}"
                tries["n"] = 0
                log.warning("too many wrong setup codes; new code: %s", rt.setup_code)
            return setup_form(request, "Wrong code. Look for the code in the server's log.", 403)
        if pw1 != pw2:
            return setup_form(request, "The passwords do not match.", 400)
        try:
            rt.set_password(pw1)
        except ValueError as e:
            return setup_form(request, str(e), 400)
        log.info("dashboard password set on the first-run page")
        return RedirectResponse("/settings", status_code=303)

    # --- settings page -------------------------------------------------------------

    def render(request: Request, res: dict | None = None, form: dict | None = None,
               models: list | None = None) -> HTMLResponse:
        _ = auth.tr(request)
        res, form = res or {}, form or {}

        def field(key: str, label: str, hint: str = "", typ: str = "text", value=None, extra: str = "") -> str:
            locked = rt.locked(key)
            v = rt.get(key) if value is None or locked else value
            note = (f"<p class=hint>{_('Set in the environment ({var} in .env): change it there.', var=FIELDS[key][0])}</p>"
                    if locked else "")
            return (f"<label>{label}<input type={typ} name={key} value='{esc(v)}' "
                    f"{'disabled' if locked else ''} {extra}></label>"
                    + (f"<p class=hint>{hint}</p>" if hint and not locked else "") + note)

        def choice(key: str, label: str, options: list[tuple[str, str]], hint: str = "") -> str:
            if rt.locked(key):
                return field(key, label)
            now = form.get(key, rt.get(key))
            opts = "".join(f"<option value='{esc(v)}' {'selected' if v == now else ''}>{esc(t)}</option>"
                           for v, t in options)
            return (f"<label>{label}<select class=wide name={key}>{opts}</select></label>"
                    + (f"<p class=hint>{hint}</p>" if hint else ""))

        def result(r) -> str:
            if not r:
                return ""
            ok, msg = r
            return f"<p class='result {'ok' if ok else 'warn'}'>{'✓' if ok else '✗'} {esc(msg)}</p>"

        def ago(ts: int) -> str:
            d = int(datetime.now(timezone.utc).timestamp()) - ts
            if d < 90:
                return _("just now")
            if d < 3600:
                return _("{n} min ago", n=d // 60)
            if d < 86400:
                return _("{n} h ago", n=d // 3600)
            return _("{n} days ago", n=d // 86400)

        buttons = (f"<div class=btns><button name=action value=test>{_('Test connection')}</button>"
                   f"<button name=action value=save class=primary>{_('Save')}</button></div>")
        server_url = f"{request.url.scheme}://{request.headers.get('host', 'server:8000')}"
        b = [f"<h1>{_('Settings')}</h1>",
             f"<p class=mut>{_('Values set in the <code>.env</code> file are shown locked and take precedence. Everything else can be changed here and applies to the next note, without a restart.')}</p>"]

        # Whisper
        t_ok = rt.transcriber() is not None
        b.append(
            "<form method=post action='/settings/whisper'><fieldset>"
            f"<legend>{_('1. Transcription: Whisper (Wyoming)')} {'✓' if t_ok else '<span class=warn>' + _('not set up') + '</span>'}</legend>"
            f"<p class=hint>{_('A Whisper server speaking the Wyoming protocol (TCP), e.g. Home Assistant’s <code>wyoming-faster-whisper</code>.')}</p>"
            + field("whisper_host", _("Address (IP or host name)"),
                    _("Do not use localhost: inside the container that is the container itself."),
                    value=form.get("whisper_host"), extra="placeholder='192.168.1.10'")
            + field("whisper_port", _("Port"), _("The Wyoming port, usually 10300."), "number",
                    form.get("whisper_port"))
            + field("whisper_language", _("Spoken language"),
                    _("Language code of the recordings, e.g. en or pt."), value=form.get("whisper_language"))
            + result(res.get("whisper")) + buttons + "</fieldset></form>")

        # Ollama
        l_ok = rt.summarizer() is not None
        model_now = form.get("ollama_model", rt.get("ollama_model"))
        if models and not rt.locked("ollama_model"):
            opts = "".join(f"<option {'selected' if m == model_now else ''}>{esc(m)}</option>" for m in models)
            model_field = (f"<label>{_('Model')}<select class=wide name=ollama_model>"
                           f"<option value=''>{_('(choose)')}</option>{opts}</select></label>")
        else:
            model_field = field("ollama_model", _("Model"),
                                _("Press “Test connection” to choose from the installed models."),
                                value=form.get("ollama_model"), extra="placeholder='qwen3:8b'")
        b.append(
            "<form method=post action='/settings/ollama'><fieldset>"
            f"<legend>{_('2. Summaries: Ollama')} {'✓' if l_ok else '<span class=warn>' + _('off') + '</span>'}</legend>"
            f"<p class=hint>{_('Writes title, summary, decisions and tasks. Without Ollama notes are only transcribed. 8–9B models work well; Qwen does well in Portuguese.')}</p>"
            + field("ollama_url", "URL", _("With http:// and the port, usually 11434. Empty to switch off."),
                    "url", form.get("ollama_url"), "placeholder='http://192.168.1.10:11434'")
            + model_field
            + field("ollama_num_ctx", _("Context (num_ctx)"),
                    _("The model's window size in tokens. Use the value the model is loaded with, or Ollama reloads it. 16384 holds ~45 min of conversation; longer is summarised in parts."),
                    "number", form.get("ollama_num_ctx"))
            + result(res.get("ollama")) + buttons + "</fieldset></form>")

        # General: time zone and languages
        langs = list(i18n.LANGS.items())
        tz_now = form.get("timezone", rt.timezone)
        if rt.locked("timezone"):
            tz_field = field("timezone", _("Time zone"))
        else:
            tzs = sorted(zoneinfo.available_timezones())
            tz_field = (f"<label>{_('Time zone')}<select class=wide name=timezone>"
                        + "".join(f"<option {'selected' if z == tz_now else ''}>{z}</option>" for z in tzs)
                        + f"</select></label><p class=hint>{_('For dates on the dashboard, in Markdown files and on the recorders’ clock.')}</p>")
        b.append(
            f"<form method=post action='/settings/general'><fieldset><legend>{_('3. General')}</legend>"
            + tz_field
            + choice("ui_language", _("Dashboard language"), [("auto", _("Automatic (browser)"))] + langs)
            + choice("device_language", _("Recorder language"), [("", _("Each recorder keeps its own"))] + langs,
                     _("Screen and setup page of the recorders; applied at their next sync."))
            + choice("summary_language", _("Summary language"), [("", _("Same as the spoken language"))] + langs,
                     _("Titles, summaries, tasks and Markdown files. Applies to new notes and to “Redo summary”."))
            + f"<p class=hint>{_('Markdown notes: <code>{path}</code> inside the container (<code>./data/notes</code> on the server).', path=esc(s.notes_dir))}</p>"
            + result(res.get("general"))
            + f"<div class=btns><button name=action value=save class=primary>{_('Save')}</button></div>"
              "</fieldset></form>")

        # Recorders
        devs = db.devices()
        rows = "".join(
            f"<tr><td>{esc(d['id'])}</td><td>{ago(d['last_seen'])}</td><td>{esc(d['firmware'] or '?')}</td>"
            f"<td>{(str(round((d['battery_mv'] - 3000) * 100 / 1120)) + ' %') if d['battery_mv'] else '?'}</td>"
            f"<td>{(str(d['rssi']) + ' dBm') if d['rssi'] else '?'}</td><td>{d['pending'] if d['pending'] is not None else '?'}</td></tr>"
            for d in devs)
        table = (f"<table class=devs><tr><th>{_('Recorder')}</th><th>{_('Seen')}</th><th>{_('Firmware')}</th>"
                 f"<th>{_('Battery')}</th><th>{_('Wi-Fi')}</th><th>{_('To upload')}</th></tr>" + rows + "</table>") \
            if devs else f"<p class=mut>{_('No recorder has connected yet.')}</p>"
        confirm = esc(_("Generate a new token? Recorders cannot upload until they get the new one.")).replace("&#x27;", "\\'")
        rotate = "" if rt.token_locked() else (
            f"<form method=post action='/settings/token' onsubmit=\"return confirm('{confirm}')\">"
            f"<button class=danger>{_('Generate new token')}</button></form>")
        b.append(
            f"<fieldset><legend>{_('4. Recorders')}</legend>"
            f"<p>{_('To connect a recorder: hold <b>BOOT for 5 s</b> until “Setup” shows. Join the recorder’s Wi-Fi network with your phone (the QR code on its screen helps), open the page that appears and fill in:')}</p>"
            f"<label>{_('Server')}<input type=text readonly value='{esc(server_url)}' onclick='this.select()'></label>"
            + (f"<p class='hint warn'>{_('You opened the dashboard through localhost: on the recorder use this server’s LAN IP address (e.g. http://192.168.1.10:8000).')}</p>"
               if urlsplit(server_url).hostname in ("localhost", "127.0.0.1", "::1") else "")
            + f"<label>{_('Token')}</label><details><summary>{_('Show the token')}</summary>"
            f"<p><code class=tok>{esc(rt.device_token)}</code></p></details>"
            + (f"<p class=hint>{_('Set in the environment (DEVICE_TOKEN in .env).')}</p>" if rt.token_locked() else "")
            + result(res.get("token"))
            + f"<h3 style='margin:1.2em 0 .3em'>{_('Last contacts')}</h3>{table}"
            + f"<div class=btns>{rotate}</div></fieldset>")

        # Firmware
        fw = firmware.current(db)
        cur = (f"<p>{_('Published: <b>{version}</b> ({kb} KB, built {built}). Recorders with another version update themselves at their next sync, when idle, with nothing to upload and enough battery.', version=esc(fw['version']), kb=fw['size'] // 1024, built=esc(fw['built']))}</p>"
               "<form method=post action='/settings/firmware/remove' style='display:inline'>"
               f"<button class=danger>{_('Withdraw')}</button></form>") if fw else \
            f"<p class=mut>{_('No firmware published: recorders do not update.')}</p>"
        b.append(
            f"<fieldset><legend>{_('5. Recorder updates (OTA)')}</legend>" + cur
            + "<form method=post action='/settings/firmware' enctype=multipart/form-data>"
              f"<label>{_('Publish firmware (<code>gravador-*-ota.bin</code> from a release, or <code>firmware/build/gravador.bin</code>)')}"
              "<input type=file name=file accept='.bin' required></label>"
            + result(res.get("firmware"))
            + f"<div class=btns><button class=primary>{_('Publish')}</button></div></form></fieldset>")

        # Password
        if rt.password_locked():
            pw = f"<p class=hint>{_('Set in the environment (DASHBOARD_PASSWORD in .env): change it there.')}</p>"
        else:
            pw = ("<form method=post action='/settings/password'>"
                  f"<label>{_('Current password')}<input type=password name=old autocomplete=current-password required></label>"
                  f"<label>{_('New password')}<input type=password name=pw1 autocomplete=new-password minlength=8 required></label>"
                  f"<label>{_('Repeat')}<input type=password name=pw2 autocomplete=new-password required></label>"
                  + result(res.get("password"))
                  + f"<div class=btns><button class=primary>{_('Change password')}</button></div></form>")
        b.append(f"<fieldset><legend>{_('6. Dashboard password')}</legend>{pw}</fieldset>")
        return layout.page(db, _("Settings"), "".join(b), "settings", lang=auth.lang(request))

    @r.get("/settings", response_class=HTMLResponse)
    def settings(request: Request):
        if (resp := auth.guard_page(request)) is not None:
            return resp
        return render(request)

    @r.post("/settings/whisper", response_class=HTMLResponse)
    async def save_whisper(request: Request, action: str = Form("save"), whisper_host: str = Form(None),
                           whisper_port: str = Form(None), whisper_language: str = Form(None)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        _ = auth.tr(request)
        form = {k: v for k, v in (("whisper_host", whisper_host), ("whisper_port", whisper_port),
                                  ("whisper_language", whisper_language)) if v is not None}
        host = form.get("whisper_host", rt.get("whisper_host"))
        lang = form.get("whisper_language", rt.get("whisper_language"))
        try:
            port = int(form.get("whisper_port", rt.get("whisper_port")))
        except ValueError:
            return render(request, {"whisper": (False, _("The port must be a number."))}, form)
        ok, msg, _x = await run_in_threadpool(checks.whisper, host, port, lang, 5, _)
        if action == "save":
            rt.update(form)
            worker.notify()
            msg = (_("Saved. ") if ok else _("Saved, but the test failed: ")) + msg
        return render(request, {"whisper": (ok, msg)}, form if action != "save" else None)

    @r.post("/settings/ollama", response_class=HTMLResponse)
    async def save_ollama(request: Request, action: str = Form("save"), ollama_url: str = Form(None),
                          ollama_model: str = Form(None), ollama_num_ctx: str = Form(None)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        _ = auth.tr(request)
        form = {k: v for k, v in (("ollama_url", ollama_url), ("ollama_model", ollama_model),
                                  ("ollama_num_ctx", ollama_num_ctx)) if v is not None}
        url = form.get("ollama_url", rt.get("ollama_url"))
        model = form.get("ollama_model", rt.get("ollama_model"))
        try:
            ctx = int(form.get("ollama_num_ctx", rt.get("ollama_num_ctx")))
        except ValueError:
            return render(request, {"ollama": (False, _("The context must be a number."))}, form)
        if not url:  # switched off
            ok, msg, extra = True, _("Summaries off: notes are only transcribed."), {}
        else:
            ok, msg, extra = await run_in_threadpool(checks.ollama, url, model, ctx, 5, _)
        if action == "save":
            rt.update(form)
            worker.notify()
            msg = (_("Saved. ") if ok else _("Saved, but the test failed: ")) + msg
        return render(request, {"ollama": (ok, msg)}, form if action != "save" else None,
                      models=extra.get("models"))

    @r.post("/settings/general", response_class=HTMLResponse)
    def save_general(request: Request, timezone_: str = Form(None, alias="timezone"),
                     ui_language: str = Form(None), device_language: str = Form(None),
                     summary_language: str = Form(None)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        _ = auth.tr(request)
        if timezone_ is not None and timezone_ not in zoneinfo.available_timezones():
            return render(request, {"general": (False, _("Unknown time zone."))})
        allowed = {"ui_language": {"auto", *i18n.LANGS}, "device_language": {"", *i18n.LANGS},
                   "summary_language": {"", *i18n.LANGS}}
        changes = {"timezone": timezone_} if timezone_ else {}
        for key, v in (("ui_language", ui_language), ("device_language", device_language),
                       ("summary_language", summary_language)):
            if v is None or rt.locked(key):
                continue
            if v not in allowed[key]:
                return render(request, {"general": (False, _("Unknown language."))})
            changes[key] = v
        rt.update(changes)
        # The page itself may have just changed language.
        return render(request, {"general": (True, auth.tr(request)("Saved."))})

    @r.post("/settings/token", response_class=HTMLResponse)
    def rotate_token(request: Request):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        _ = auth.tr(request)
        try:
            rt.rotate_token()
        except PermissionError:
            return render(request, {"token": (False, _("The token is set in .env."))})
        return render(request, {"token": (True, _("New token generated. Update it on each recorder (BOOT 5 s → setup)."))})

    @r.post("/settings/firmware", response_class=HTMLResponse)
    async def upload_firmware(request: Request, file: UploadFile = File(...)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        data = await file.read(firmware.MAX_SIZE + 1)
        try:
            fw = await run_in_threadpool(firmware.publish, db, s.firmware_dir, data)
        except firmware.BadImage as e:
            return render(request, {"firmware": (False, auth.tr(request)(e.msg, **e.kw))})
        log.info("firmware %s published (%d bytes)", fw["version"], fw["size"])
        return render(request, {"firmware": (True, auth.tr(request)("Firmware {version} published.", version=fw["version"]))})

    @r.post("/settings/firmware/remove", response_class=HTMLResponse)
    def remove_firmware(request: Request):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        firmware.withdraw(db, s.firmware_dir)
        return render(request, {"firmware": (True, auth.tr(request)("Firmware withdrawn: recorders stay as they are."))})

    @r.post("/settings/password", response_class=HTMLResponse)
    def change_password(request: Request, old: str = Form(""), pw1: str = Form(""), pw2: str = Form("")):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        _ = auth.tr(request)
        if not rt.check_password(old):
            return render(request, {"password": (False, _("The current password is wrong."))})
        if pw1 != pw2:
            return render(request, {"password": (False, _("The new passwords do not match."))})
        try:
            rt.set_password(pw1)
        except (ValueError, PermissionError) as e:
            return render(request, {"password": (False, _(str(e)))})
        return render(request, {"password": (True, _("Password changed. The browser will ask for the new one."))})

    return r
