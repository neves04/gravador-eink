"""First-run setup and the settings page (pt-PT).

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

from . import checks, firmware, layout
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

    def setup_form(msg: str = "", status: int = 200) -> HTMLResponse:
        body = (
            "<h1>Configuração inicial</h1>"
            "<p>Bem-vindo. Escolhe a password do painel. Para provar que és tu quem instalou "
            "o servidor, indica o código que aparece no registo (log) do servidor:</p>"
            "<pre class=card>docker compose logs gravador | grep setup</pre>"
            + (f"<p class='result warn'>{esc(msg)}</p>" if msg else "")
            + "<form method=post><fieldset><legend>Acesso ao painel</legend>"
            "<label>Código do registo<input type=text name=code autocomplete=off required "
            "placeholder='0000-0000'></label>"
            "<label>Nova password (mínimo 8 caracteres)<input type=password name=pw1 "
            "autocomplete=new-password required minlength=8></label>"
            "<label>Repete a password<input type=password name=pw2 autocomplete=new-password required></label>"
            "<p class=hint>Ao entrares no painel o browser pede utilizador e password: o "
            "utilizador pode ser qualquer um.</p>"
            "<div class=btns><button class=primary>Guardar e continuar</button></div>"
            "</fieldset></form>")
        return layout.page(db, "Configuração inicial", body, nav=False, status=status)

    @r.get("/setup", response_class=HTMLResponse)
    def setup_page():
        if rt.has_password():
            return RedirectResponse("/settings", status_code=303)
        return setup_form()

    @r.post("/setup", response_class=HTMLResponse)
    def setup_save(request: Request, code: str = Form(""), pw1: str = Form(""), pw2: str = Form("")):
        if rt.has_password():
            return RedirectResponse("/settings", status_code=303)
        if not auth.same_site(request):
            return setup_form("Pedido recusado (origem diferente).", 403)
        if not rt.setup_code or not hmac.compare_digest(code.strip().encode(), rt.setup_code.encode()):
            tries["n"] += 1
            if tries["n"] >= MAX_SETUP_TRIES:  # guessing: issue a new code
                rt.setup_code = f"{secrets.randbelow(10**4):04d}-{secrets.randbelow(10**4):04d}"
                tries["n"] = 0
                log.warning("too many wrong setup codes; new code: %s", rt.setup_code)
            return setup_form("Código errado. Vê o código no registo do servidor.", 403)
        if pw1 != pw2:
            return setup_form("As passwords não coincidem.", 400)
        try:
            rt.set_password(pw1)
        except ValueError as e:
            return setup_form(str(e), 400)
        log.info("dashboard password set on the first-run page")
        return RedirectResponse("/settings", status_code=303)

    # --- settings page -------------------------------------------------------------

    def field(key: str, label: str, hint: str = "", typ: str = "text", value=None, extra: str = "") -> str:
        locked = rt.locked(key)
        v = rt.get(key) if value is None or locked else value
        note = f"<p class=hint>Definido no ambiente ({FIELDS[key][0]} no .env): altera lá.</p>" if locked else ""
        return (f"<label>{label}<input type={typ} name={key} value='{esc(v)}' "
                f"{'disabled' if locked else ''} {extra}></label>"
                + (f"<p class=hint>{hint}</p>" if hint and not locked else "") + note)

    def result(res) -> str:
        if not res:
            return ""
        ok, msg = res
        return f"<p class='result {'ok' if ok else 'warn'}'>{'✓' if ok else '✗'} {esc(msg)}</p>"

    def ago(ts: int) -> str:
        d = int(datetime.now(timezone.utc).timestamp()) - ts
        if d < 90:
            return "agora mesmo"
        if d < 3600:
            return f"há {d // 60} min"
        if d < 86400:
            return f"há {d // 3600} h"
        return f"há {d // 86400} dias"

    def render(request: Request, res: dict | None = None, form: dict | None = None,
               models: list | None = None) -> HTMLResponse:
        res, form = res or {}, form or {}
        server_url = f"{request.url.scheme}://{request.headers.get('host', 'servidor:8000')}"
        b = ["<h1>Definições</h1>",
             "<p class=mut>Valores definidos no ficheiro <code>.env</code> aparecem bloqueados e "
             "têm prioridade. Tudo o resto pode ser mudado aqui e aplica-se à próxima nota, sem "
             "reiniciar.</p>"]

        # Whisper
        t_ok = rt.transcriber() is not None
        b.append(
            "<form method=post action='/settings/whisper'><fieldset>"
            f"<legend>1. Transcrição: Whisper (Wyoming) {'✓' if t_ok else '<span class=warn>por configurar</span>'}</legend>"
            "<p class=hint>Servidor Whisper com o protocolo Wyoming (TCP), por exemplo o "
            "<code>wyoming-faster-whisper</code> do Home Assistant.</p>"
            + field("whisper_host", "Endereço (IP ou nome na rede)", "Não uses localhost: dentro do "
                    "container é o próprio container.", value=form.get("whisper_host"),
                    extra="placeholder='192.168.1.10'")
            + field("whisper_port", "Porta", "A porta Wyoming, normalmente 10300.", "number",
                    form.get("whisper_port"))
            + field("whisper_language", "Língua", "Código da língua, por exemplo pt ou en.",
                    value=form.get("whisper_language"))
            + result(res.get("whisper"))
            + "<div class=btns><button name=action value=test>Testar ligação</button>"
              "<button name=action value=save class=primary>Guardar</button></div></fieldset></form>")

        # Ollama
        l_ok = rt.summarizer() is not None
        model_now = form.get("ollama_model", rt.get("ollama_model"))
        if models and not rt.locked("ollama_model"):
            opts = "".join(f"<option {'selected' if m == model_now else ''}>{esc(m)}</option>" for m in models)
            model_field = (f"<label>Modelo<select class=wide name=ollama_model>"
                           f"<option value=''>(escolhe)</option>{opts}</select></label>")
        else:
            model_field = field("ollama_model", "Modelo", "Carrega em “Testar ligação” para escolher "
                                "da lista dos modelos instalados.", value=form.get("ollama_model"),
                                extra="placeholder='qwen3:8b'")
        b.append(
            "<form method=post action='/settings/ollama'><fieldset>"
            f"<legend>2. Resumos: Ollama {'✓' if l_ok else '<span class=warn>desligado</span>'}</legend>"
            "<p class=hint>Gera título, resumo, decisões e tarefas. Sem Ollama as notas ficam só "
            "transcritas. Modelos de 8–9B funcionam bem; em português, Qwen dá bons resultados.</p>"
            + field("ollama_url", "URL", "Com http:// e a porta, normalmente 11434. Vazio para desligar.",
                    "url", form.get("ollama_url"), "placeholder='http://192.168.1.10:11434'")
            + model_field
            + field("ollama_num_ctx", "Contexto (num_ctx)", "Tamanho da janela do modelo, em tokens. "
                    "Usa o mesmo valor com que o modelo está carregado, senão o Ollama recarrega-o. "
                    "16384 chega para ~45 min de conversa; mais longo é resumido por partes.",
                    "number", form.get("ollama_num_ctx"))
            + result(res.get("ollama"))
            + "<div class=btns><button name=action value=test>Testar ligação</button>"
              "<button name=action value=save class=primary>Guardar</button></div></fieldset></form>")

        # General
        tz_now = form.get("timezone", rt.timezone)
        if rt.locked("timezone"):
            tz_field = field("timezone", "Fuso horário")
        else:
            tzs = sorted(zoneinfo.available_timezones())
            tz_field = ("<label>Fuso horário<select class=wide name=timezone>"
                        + "".join(f"<option {'selected' if z == tz_now else ''}>{z}</option>" for z in tzs)
                        + "</select></label><p class=hint>Para as datas do painel e dos ficheiros Markdown.</p>")
        b.append(
            "<form method=post action='/settings/general'><fieldset><legend>3. Geral</legend>"
            + tz_field
            + f"<p class=hint>Notas em Markdown: <code>{esc(s.notes_dir)}</code> dentro do container "
              "(<code>./data/notes</code> no servidor).</p>"
            + result(res.get("general"))
            + "<div class=btns><button name=action value=save class=primary>Guardar</button></div>"
              "</fieldset></form>")

        # Recorders
        devs = db.devices()
        rows = "".join(
            f"<tr><td>{esc(d['id'])}</td><td>{ago(d['last_seen'])}</td><td>{esc(d['firmware'] or '?')}</td>"
            f"<td>{(str(round((d['battery_mv'] - 3000) * 100 / 1120)) + ' %') if d['battery_mv'] else '?'}</td>"
            f"<td>{(str(d['rssi']) + ' dBm') if d['rssi'] else '?'}</td><td>{d['pending'] if d['pending'] is not None else '?'}</td></tr>"
            for d in devs)
        table = ("<table class=devs><tr><th>Gravador</th><th>Visto</th><th>Firmware</th><th>Bateria</th>"
                 "<th>Wi-Fi</th><th>Por enviar</th></tr>" + rows + "</table>") if devs else \
            "<p class=mut>Nenhum gravador ligou ainda.</p>"
        rotate = "" if rt.token_locked() else (
            "<form method=post action='/settings/token' onsubmit=\"return confirm('Gerar um token novo? "
            "Os gravadores deixam de conseguir enviar até receberem o token novo.')\">"
            "<button class=danger>Gerar token novo</button></form>")
        b.append(
            "<fieldset><legend>4. Gravadores</legend>"
            "<p>Para ligar um gravador: no aparelho, segura <b>BOOT 5 s</b> até aparecer "
            "“Configuração”. Liga o telemóvel à rede Wi-Fi do gravador (o código QR no ecrã ajuda), "
            "abre a página que aparece e preenche:</p>"
            f"<label>Servidor<input type=text readonly value='{esc(server_url)}' onclick='this.select()'></label>"
            + ("<p class='hint warn'>Abriste o painel por localhost: no gravador usa o endereço IP "
               "deste servidor na rede (por exemplo http://192.168.1.10:8000).</p>"
               if urlsplit(server_url).hostname in ("localhost", "127.0.0.1", "::1") else "")
            + "<label>Token</label><details><summary>Mostrar o token</summary>"
            f"<p><code class=tok>{esc(rt.device_token)}</code></p></details>"
            + ("<p class=hint>Definido no ambiente (DEVICE_TOKEN no .env).</p>" if rt.token_locked() else "")
            + result(res.get("token"))
            + f"<h3 style='margin:1.2em 0 .3em'>Últimos contactos</h3>{table}"
            + f"<div class=btns>{rotate}</div></fieldset>")

        # Firmware
        fw = firmware.current(db)
        cur = (f"<p>Publicado: <b>{esc(fw['version'])}</b> ({fw['size'] // 1024} KB, compilado "
               f"{esc(fw['built'])}). Os gravadores com outra versão atualizam-se sozinhos na próxima "
               "sincronização, quando estiverem ligados ao carregador.</p>"
               "<form method=post action='/settings/firmware/remove' style='display:inline'>"
               "<button class=danger>Retirar</button></form>") if fw else \
            "<p class=mut>Nenhum firmware publicado: os gravadores não se atualizam.</p>"
        b.append(
            "<fieldset><legend>5. Atualizações do gravador (OTA)</legend>" + cur
            + "<form method=post action='/settings/firmware' enctype=multipart/form-data>"
              "<label>Publicar firmware (<code>gravador.bin</code> de uma release ou de "
              "<code>firmware/build/</code>)<input type=file name=file accept='.bin' required></label>"
            + result(res.get("firmware"))
            + "<div class=btns><button class=primary>Publicar</button></div></form></fieldset>")

        # Password
        if rt.password_locked():
            pw = "<p class=hint>Definida no ambiente (DASHBOARD_PASSWORD no .env): altera lá.</p>"
        else:
            pw = ("<form method=post action='/settings/password'>"
                  "<label>Password atual<input type=password name=old autocomplete=current-password required></label>"
                  "<label>Nova password<input type=password name=pw1 autocomplete=new-password minlength=8 required></label>"
                  "<label>Repete<input type=password name=pw2 autocomplete=new-password required></label>"
                  + result(res.get("password"))
                  + "<div class=btns><button class=primary>Mudar password</button></div></form>")
        b.append(f"<fieldset><legend>6. Password do painel</legend>{pw}</fieldset>")
        return layout.page(db, "Definições", "".join(b), "settings")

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
        form = {k: v for k, v in (("whisper_host", whisper_host), ("whisper_port", whisper_port),
                                  ("whisper_language", whisper_language)) if v is not None}
        host = form.get("whisper_host", rt.get("whisper_host"))
        lang = form.get("whisper_language", rt.get("whisper_language"))
        try:
            port = int(form.get("whisper_port", rt.get("whisper_port")))
        except ValueError:
            return render(request, {"whisper": (False, "A porta tem de ser um número.")}, form)
        ok, msg, _ = await run_in_threadpool(checks.whisper, host, port, lang)
        if action == "save":
            rt.update(form)
            worker.notify()
            msg = ("Guardado. " if ok else "Guardado, mas o teste falhou: ") + msg
        return render(request, {"whisper": (ok, msg)}, form if action != "save" else None)

    @r.post("/settings/ollama", response_class=HTMLResponse)
    async def save_ollama(request: Request, action: str = Form("save"), ollama_url: str = Form(None),
                          ollama_model: str = Form(None), ollama_num_ctx: str = Form(None)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        form = {k: v for k, v in (("ollama_url", ollama_url), ("ollama_model", ollama_model),
                                  ("ollama_num_ctx", ollama_num_ctx)) if v is not None}
        url = form.get("ollama_url", rt.get("ollama_url"))
        model = form.get("ollama_model", rt.get("ollama_model"))
        try:
            ctx = int(form.get("ollama_num_ctx", rt.get("ollama_num_ctx")))
        except ValueError:
            return render(request, {"ollama": (False, "O contexto tem de ser um número.")}, form)
        if not url:  # switched off
            ok, msg, extra = True, "Resumos desligados: as notas ficam só transcritas.", {}
        else:
            ok, msg, extra = await run_in_threadpool(checks.ollama, url, model, ctx)
        if action == "save":
            rt.update(form)
            worker.notify()
            msg = ("Guardado. " if ok else "Guardado, mas o teste falhou: ") + msg
        return render(request, {"ollama": (ok, msg)}, form if action != "save" else None,
                      models=extra.get("models"))

    @r.post("/settings/general", response_class=HTMLResponse)
    def save_general(request: Request, timezone_: str = Form(None, alias="timezone")):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        if timezone_ is not None and timezone_ not in zoneinfo.available_timezones():
            return render(request, {"general": (False, "Fuso horário desconhecido.")})
        rt.update({"timezone": timezone_} if timezone_ else {})
        return render(request, {"general": (True, "Guardado.")})

    @r.post("/settings/token", response_class=HTMLResponse)
    def rotate_token(request: Request):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        try:
            rt.rotate_token()
        except PermissionError:
            return render(request, {"token": (False, "O token está definido no .env.")})
        return render(request, {"token": (True, "Token novo gerado. Atualiza-o em cada gravador "
                                                "(BOOT 5 s → configuração).")})

    @r.post("/settings/firmware", response_class=HTMLResponse)
    async def upload_firmware(request: Request, file: UploadFile = File(...)):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        data = await file.read(firmware.MAX_SIZE + 1)
        try:
            fw = await run_in_threadpool(firmware.publish, db, s.firmware_dir, data)
        except firmware.BadImage as e:
            return render(request, {"firmware": (False, str(e))})
        log.info("firmware %s published (%d bytes)", fw["version"], fw["size"])
        return render(request, {"firmware": (True, f"Firmware {fw['version']} publicado.")})

    @r.post("/settings/firmware/remove", response_class=HTMLResponse)
    def remove_firmware(request: Request):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        firmware.withdraw(db, s.firmware_dir)
        return render(request, {"firmware": (True, "Firmware retirado: os gravadores ficam como estão.")})

    @r.post("/settings/password", response_class=HTMLResponse)
    def change_password(request: Request, old: str = Form(""), pw1: str = Form(""), pw2: str = Form("")):
        if (resp := auth.guard_post(request)) is not None:
            return resp
        if not rt.check_password(old):
            return render(request, {"password": (False, "A password atual está errada.")})
        if pw1 != pw2:
            return render(request, {"password": (False, "As passwords novas não coincidem.")})
        try:
            rt.set_password(pw1)
        except (ValueError, PermissionError) as e:
            return render(request, {"password": (False, str(e))})
        return render(request, {"password": (True, "Password mudada. O browser vai pedir a nova.")})

    return r
