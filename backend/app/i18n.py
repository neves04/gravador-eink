"""Interface languages.

Source strings are English. Each other language has a catalog that maps the English
text to its translation; a missing entry falls back to English (tests/test_i18n.py checks
that every string passed to `_()` has a translation). To add a language, add it to LANGS
and give it a catalog in CATALOGS.

Three independent choices on the settings page (runtime.py):
- ui_language: dashboard and settings pages ("auto" follows the browser);
- device_language: recorder screen and setup page (sent to the recorders);
- summary_language: titles, summaries and tasks written by the model, and Markdown files.
"""
from __future__ import annotations

from typing import Callable

LANGS = {"en": "English", "pt": "Português"}
HTML_LANG = {"en": "en", "pt": "pt-PT"}
DEFAULT = "en"

Translator = Callable[..., str]


def normalize(code: str | None) -> str:
    """'pt-PT', 'pt_BR', 'PT' -> 'pt'; unknown -> ''."""
    base = (code or "").strip().lower().replace("_", "-").split("-")[0]
    return base if base in LANGS else ""


def from_accept_language(header: str | None) -> str:
    """Best supported language in an Accept-Language header (by q value), or DEFAULT."""
    best, best_q = DEFAULT, -1.0
    for i, part in enumerate((header or "").split(",")):
        code, _, params = part.strip().partition(";")
        q = 1.0
        if params.strip().startswith("q="):
            try:
                q = float(params.strip()[2:])
            except ValueError:
                q = 0.0
        q -= i * 1e-6  # earlier entries win ties
        lang = normalize(code)
        if lang and q > best_q:
            best, best_q = lang, q
    return best


def translator(lang: str) -> Translator:
    """_("Text with {n} items", n=3): translated, then formatted with the keywords."""
    catalog = CATALOGS.get(lang, {})

    def _(text: str, **kw) -> str:
        out = catalog.get(text, text)
        return out.format(**kw) if kw else out
    return _


PT: dict[str, str] = {
    # --- layout / navigation
    "Notes": "Notas",
    "Tasks": "Tarefas",
    "Settings": "Definições",
    "{n} processing": "{n} em processamento",
    " · {n} with errors": " · {n} com erro",
    "Authentication required": "Autenticação necessária",
    # --- dashboard: list
    "queued": "na fila",
    "transcribing": "a transcrever",
    "transcribed": "transcrita",
    "summarizing": "a resumir",
    "done": "pronta",
    "error": "erro",
    "Note": "Nota",
    "Meeting": "Reunião",
    "Call": "Chamada",
    "Idea": "Ideia",
    "List": "Lista",
    "Other": "Outro",
    "Search titles, summaries and transcripts": "Pesquisar títulos, resumos e transcrições",
    "All": "Todos",
    "Search": "Pesquisar",
    "Tag <b>#{tag}</b> · <a href=/>clear</a>": "Etiqueta <b>#{tag}</b> · <a href=/>limpar</a>",
    "No notes for this search.": "Sem notas para esta pesquisa.",
    "No notes yet. Record one on the device and it shows up here once uploaded, or <a href=/upload>upload a file</a>.":
        "Sem notas ainda. Grava uma no aparelho e ela aparece aqui depois de enviada, ou "
        "<a href=/upload>carrega um ficheiro</a>.",
    "Untitled note": "Nota sem título",
    "Processing…": "A processar…",
    "1 task": "1 tarefa",
    "{n} tasks": "{n} tarefas",
    "{m} min {s} s": "{m} min {s} s",
    "{s} s": "{s} s",
    # --- dashboard: tasks
    "{owner} (probable)": "{owner} (provável)",
    "due: {due}": "prazo: {due}",
    "Mark as to do": "Marcar como por fazer",
    "Mark as done": "Marcar como feita",
    "open only": "só por fazer",
    "show done": "mostrar feitas",
    "No open tasks.": "Nenhuma tarefa por fazer.",
    # --- dashboard: note
    "Not found": "Não encontrada",
    "This note does not exist (deleted?). <a href=/>Back</a>":
        "Esta nota não existe (foi apagada?). <a href=/>Voltar</a>",
    "Note {id}": "Nota {id}",
    "Last error: {error}": "Último erro: {error}",
    "Summary": "Resumo",
    "(probable)": "(provável)",
    "Participants:": "Participantes:",
    "Decisions": "Decisões",
    "Key points": "Pontos principais",
    "Open questions": "Em aberto",
    "Automatic summary. Who said what is deduced from the content and may be wrong.":
        "Resumo automático. Quem disse o quê é deduzido do conteúdo e pode estar errado.",
    "Transcript": "Transcrição",
    "Not transcribed yet.": "Ainda não transcrita.",
    "Redo summary": "Refazer resumo",
    "Transcribe again": "Transcrever de novo",
    "Delete this note, its audio and tasks? This cannot be undone.":
        "Apagar esta nota, o áudio e as tarefas? Não dá para desfazer.",
    "Delete": "Apagar",
    # --- first run
    "First-time setup": "Configuração inicial",
    "Welcome. Choose the dashboard password. To prove you installed the server, enter "
    "the code shown in the server’s log:":
        "Bem-vindo. Escolhe a password do painel. Para provar que és tu quem instalou o "
        "servidor, indica o código que aparece no registo (log) do servidor:",
    "Dashboard access": "Acesso ao painel",
    "Code from the log": "Código do registo",
    "New password (at least 8 characters)": "Nova password (mínimo 8 caracteres)",
    "Repeat the password": "Repete a password",
    "When you open the dashboard the browser asks for a user name and password: any user "
    "name works.":
        "Ao entrares no painel o browser pede utilizador e password: o utilizador pode ser "
        "qualquer um.",
    "Save and continue": "Guardar e continuar",
    "Request refused (different origin).": "Pedido recusado (origem diferente).",
    "Wrong code. Look for the code in the server's log.":
        "Código errado. Vê o código no registo do servidor.",
    "The passwords do not match.": "As passwords não coincidem.",
    "The password needs at least 8 characters.": "A password precisa de pelo menos 8 caracteres.",
    # --- settings: common
    "Initial value from .env ({var}); what you save here takes its place.":
        "Valor inicial do .env ({var}); o que guardares aqui passa a valer.",
    "just now": "agora mesmo",
    "{n} min ago": "há {n} min",
    "{n} h ago": "há {n} h",
    "{n} days ago": "há {n} dias",
    "Changes apply to the next note, without a restart. Values from the <code>.env</code> "
    "file are only the starting point: what you save here takes their place.":
        "As mudanças aplicam-se à próxima nota, sem reiniciar. Os valores do ficheiro "
        "<code>.env</code> são só o ponto de partida: o que guardares aqui passa a valer.",
    "Test connection": "Testar ligação",
    "Save": "Guardar",
    "Saved.": "Guardado.",
    "Saved. ": "Guardado. ",
    "Saved, but the test failed: ": "Guardado, mas o teste falhou: ",
    # --- settings: Whisper
    "1. Transcription: Whisper (Wyoming)": "1. Transcrição: Whisper (Wyoming)",
    "not set up": "por configurar",
    "A Whisper server speaking the Wyoming protocol (TCP), e.g. Home Assistant’s "
    "<code>wyoming-faster-whisper</code>.":
        "Servidor Whisper com o protocolo Wyoming (TCP), por exemplo o "
        "<code>wyoming-faster-whisper</code> do Home Assistant.",
    "Address (IP or host name)": "Endereço (IP ou nome na rede)",
    "Do not use localhost: inside the container that is the container itself.":
        "Não uses localhost: dentro do container é o próprio container.",
    "Port": "Porta",
    "The Wyoming port, usually 10300.": "A porta Wyoming, normalmente 10300.",
    "Spoken language": "Língua falada",
    "Language code of the recordings, e.g. en or pt.": "Código da língua das gravações, por exemplo pt ou en.",
    "The port must be a number.": "A porta tem de ser um número.",
    # --- settings: Ollama
    "2. Summaries: Ollama": "2. Resumos: Ollama",
    "off": "desligado",
    "Model": "Modelo",
    "(choose)": "(escolhe)",
    "Press “Test connection” to choose from the installed models.":
        "Carrega em “Testar ligação” para escolher da lista dos modelos instalados.",
    "Writes title, summary, decisions and tasks. Without Ollama notes are only "
    "transcribed. 8–9B models work well; Qwen does well in Portuguese.":
        "Gera título, resumo, decisões e tarefas. Sem Ollama as notas ficam só transcritas. "
        "Modelos de 8–9B funcionam bem; em português, Qwen dá bons resultados.",
    "With http:// and the port, usually 11434. Empty to switch off.":
        "Com http:// e a porta, normalmente 11434. Vazio para desligar.",
    "Context (num_ctx)": "Contexto (num_ctx)",
    "The model's window size in tokens. Use the value the model is loaded with, or Ollama "
    "reloads it. 16384 holds ~45 min of conversation; longer is summarised in parts.":
        "Tamanho da janela do modelo, em tokens. Usa o mesmo valor com que o modelo está "
        "carregado, senão o Ollama recarrega-o. 16384 chega para ~45 min de conversa; mais "
        "longo é resumido por partes.",
    "The context must be a number.": "O contexto tem de ser um número.",
    "Summaries off: notes are only transcribed.": "Resumos desligados: as notas ficam só transcritas.",
    # --- settings: general / languages
    "3. General": "3. Geral",
    "Time zone": "Fuso horário",
    "For dates on the dashboard, in Markdown files and on the recorders’ clock.":
        "Para as datas do painel, dos ficheiros Markdown e o relógio dos gravadores.",
    "Markdown notes: <code>{path}</code> inside the container (<code>./data/notes</code> on "
    "the server).":
        "Notas em Markdown: <code>{path}</code> dentro do container (<code>./data/notes</code> "
        "no servidor).",
    "Unknown time zone.": "Fuso horário desconhecido.",
    "Dashboard language": "Língua do painel",
    "Automatic (browser)": "Automática (browser)",
    "Recorder language": "Língua dos gravadores",
    "Each recorder keeps its own": "Cada gravador mantém a sua",
    "Screen and setup page of the recorders; applied at their next sync.":
        "Ecrã e página de configuração dos gravadores; aplica-se na próxima sincronização.",
    "Summary language": "Língua dos resumos",
    "Same as the spoken language": "A mesma da língua falada",
    "Titles, summaries, tasks and Markdown files. Applies to new notes and to “Redo summary”.":
        "Títulos, resumos, tarefas e ficheiros Markdown. Aplica-se às notas novas e a "
        "“Refazer resumo”.",
    "Unknown language.": "Língua desconhecida.",
    # --- settings: recorders
    "4. Recorders": "4. Gravadores",
    "Recorder": "Gravador",
    "Seen": "Visto",
    "Firmware": "Firmware",
    "Battery": "Bateria",
    "Wi-Fi": "Wi-Fi",
    "To upload": "Por enviar",
    "No recorder has connected yet.": "Nenhum gravador ligou ainda.",
    "Generate a new token? Recorders cannot upload until they get the new one.":
        "Gerar um token novo? Os gravadores deixam de conseguir enviar até receberem o token novo.",
    "Generate new token": "Gerar token novo",
    "To connect a recorder: hold <b>BOOT for 5 s</b> until “Setup” shows. Join the "
    "recorder’s Wi-Fi network with your phone (the QR code on its screen helps), open the "
    "page that appears and fill in:":
        "Para ligar um gravador: no aparelho, segura <b>BOOT 5 s</b> até aparecer "
        "“Configuração”. Liga o telemóvel à rede Wi-Fi do gravador (o código QR no ecrã "
        "ajuda), abre a página que aparece e preenche:",
    "Server": "Servidor",
    "You opened the dashboard through localhost: on the recorder use this server’s LAN IP "
    "address (e.g. http://192.168.1.10:8000).":
        "Abriste o painel por localhost: no gravador usa o endereço IP deste servidor na rede "
        "(por exemplo http://192.168.1.10:8000).",
    "Token": "Token",
    "Show the token": "Mostrar o token",
    "Set in the environment (DEVICE_TOKEN in .env).": "Definido no ambiente (DEVICE_TOKEN no .env).",
    "Last contacts": "Últimos contactos",
    "The token is set in .env.": "O token está definido no .env.",
    "New token generated. Update it on each recorder (BOOT 5 s → setup).":
        "Token novo gerado. Atualiza-o em cada gravador (BOOT 5 s → configuração).",
    # --- settings: firmware
    "5. Recorder updates (OTA)": "5. Atualizações do gravador (OTA)",
    "Published: <b>{version}</b> ({kb} KB, built {built}). Recorders with another version "
    "update themselves at their next sync, when idle, with nothing to upload and enough "
    "battery.":
        "Publicado: <b>{version}</b> ({kb} KB, compilado {built}). Os gravadores com outra "
        "versão atualizam-se sozinhos na próxima sincronização, quando estiverem parados, sem "
        "notas por enviar e com bateria suficiente.",
    "Withdraw": "Retirar",
    "No firmware published: recorders do not update.":
        "Nenhum firmware publicado: os gravadores não se atualizam.",
    "Publish firmware (<code>gravador-*-ota.bin</code> from a release, or "
    "<code>firmware/build/gravador.bin</code>)":
        "Publicar firmware (<code>gravador-*-ota.bin</code> de uma release, ou "
        "<code>firmware/build/gravador.bin</code>)",
    "Publish": "Publicar",
    "Firmware {version} published.": "Firmware {version} publicado.",
    "Firmware withdrawn: recorders stay as they are.":
        "Firmware retirado: os gravadores ficam como estão.",
    "this is not an ESP32 firmware image (gravador.bin)":
        "isto não é uma imagem de firmware ESP32 (gravador.bin)",
    "image too large ({kb} KB, at most {max_kb} KB)":
        "imagem grande demais ({kb} KB, máximo {max_kb} KB)",
    "image without an application description: is it build/gravador.bin?":
        "imagem sem descrição de aplicação: é o ficheiro build/gravador.bin?",
    "firmware of another project ({project}), not of the recorder":
        "firmware de outro projeto ({project}), não do gravador",
    "invalid version in the image": "versão inválida na imagem",
    # --- settings: password
    "6. Dashboard password": "6. Password do painel",
    "Set in the environment (DASHBOARD_PASSWORD in .env): change it there.":
        "Definida no ambiente (DASHBOARD_PASSWORD no .env): altera lá.",
    "Current password": "Password atual",
    "New password": "Nova password",
    "Repeat": "Repete",
    "Change password": "Mudar password",
    "The current password is wrong.": "A password atual está errada.",
    "The new passwords do not match.": "As passwords novas não coincidem.",
    "Password changed. The browser will ask for the new one.":
        "Password mudada. O browser vai pedir a nova.",
    # --- connection tests (checks.py)
    "Enter the Whisper server's address.": "Indica o endereço do servidor Whisper.",
    "the server closed the connection": "o servidor fechou a ligação",
    "Could not connect to {host}:{port} ({error}). Check the address and port (Wyoming "
    "uses TCP, not HTTP).":
        "Não foi possível ligar a {host}:{port} ({error}). Confirma o endereço e a porta "
        "(Wyoming usa TCP, não HTTP).",
    "Connected, but the server announces no speech-to-text (ASR) model. Is it a Wyoming "
    "Whisper server?":
        "Ligou, mas o servidor não anuncia nenhum modelo de transcrição (ASR). É mesmo um "
        "servidor Whisper Wyoming?",
    "Connected ({names}), but the model does not list the language '{lang}'.":
        "Ligou ({names}), mas o modelo não indica suporte para a língua '{lang}'.",
    "Connected. Model: {names}.": "Ligado. Modelo: {names}.",
    "Enter the Ollama URL (e.g. http://192.168.1.10:11434).":
        "Indica o URL do Ollama (por exemplo http://192.168.1.10:11434).",
    "Could not connect to {url} ({error}). Check the URL and port.":
        "Não foi possível ligar a {url} ({error}). Confirma o URL e a porta.",
    "Connected, but Ollama has no models installed (ollama pull <model>).":
        "Ligou, mas o Ollama não tem modelos instalados (ollama pull <modelo>).",
    "Connected. Choose one of the {n} models.": "Ligado. Escolhe um dos {n} modelos.",
    "Connected, but the model '{model}' is not installed in Ollama.":
        "Ligou, mas o modelo '{model}' não está instalado no Ollama.",
    "Connected. Model '{model}' installed.": "Ligado. Modelo '{model}' instalado.",
    " Note: it is loaded with context {loaded} and this page says {ctx}; using this value "
    "makes Ollama reload the model.":
        " Atenção: está carregado com contexto {loaded} e aqui está {ctx}; ao usar este valor "
        "o Ollama recarrega o modelo.",
    " Already loaded in memory.": " Já está carregado em memória.",
    # --- notes from files (uploads.py, media.py)
    "Upload": "Carregar",
    "Upload a file": "Carregar um ficheiro",
    "Add a note from an audio or video file instead of the recorder: a voice message, a call or meeting recorded on the phone or computer, a video.":
        "Cria uma nota a partir de um ficheiro de áudio ou vídeo em vez do gravador: uma mensagem "
        "de voz, uma chamada ou reunião gravada no telemóvel ou no computador, um vídeo.",
    "Only the sound is kept. The note is transcribed and summarised like a recording, one at a time. Up to {mb} MB per file.":
        "Só se guarda o som. A nota é transcrita e resumida como uma gravação, uma de cada vez. "
        "Até {mb} MB por ficheiro.",
    "ffmpeg is not installed on the server, so files cannot be converted. The Docker image includes it.":
        "O ffmpeg não está instalado no servidor, por isso não é possível converter ficheiros. "
        "A imagem Docker já o inclui.",
    "Files": "Ficheiros",
    "Audio: m4a, mp3, wav, ogg/opus, flac, aac, amr, wma. Video: mp4, mov, mkv, webm, avi, 3gp.":
        "Áudio: m4a, mp3, wav, ogg/opus, flac, aac, amr, wma. Vídeo: mp4, mov, mkv, webm, avi, 3gp.",
    "This page needs JavaScript.": "Esta página precisa de JavaScript.",
    "Uploading {pct}%…": "A enviar {pct}%…",
    "Converting the sound…": "A converter o som…",
    "Added": "Adicionada",
    "Already uploaded": "Já tinha sido carregado",
    "open the note": "abrir a nota",
    "Failed": "Falhou",
    "Connection lost: try again.": "A ligação caiu: tenta outra vez.",
    "Too large": "Demasiado grande",
    "ffmpeg is not installed on the server.": "O ffmpeg não está instalado no servidor.",
    "The file is larger than {mb} MB.": "O ficheiro tem mais de {mb} MB.",
    "The file is empty.": "O ficheiro está vazio.",
    "The file took too long to convert.": "O ficheiro demorou demasiado a converter.",
    "This file is not a supported audio or video file.":
        "Este ficheiro não é um áudio ou vídeo suportado.",
    "This file has no sound.": "Este ficheiro não tem som.",
    "The sound of this file could not be converted.": "Não foi possível converter o som deste ficheiro.",
    "Uploaded file": "Ficheiro carregado",
    "The Markdown file was changed outside the dashboard, so it is no longer updated from here.":
        "O ficheiro Markdown foi alterado fora do painel, por isso deixou de ser atualizado daqui.",
}

CATALOGS: dict[str, dict[str, str]] = {"en": {}, "pt": PT}
