"""Phase 6: summaries with Ollama, tasks, Markdown export, dashboard actions."""
import hashlib
import importlib.util
import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from app import markdown
from app.config import Settings
from app.llm import InvalidAnswer, Note, OllamaClient, drop_invented_names, split_transcript
from app.main import create_app

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DASH = ("eu", "dash-password-123")
SAME_SITE = {"Origin": "http://testserver"}

_sim = importlib.util.spec_from_file_location(
    "sim", pathlib.Path(__file__).parent.parent / "tools" / "simulate_device.py")
sim = importlib.util.module_from_spec(_sim)
_sim.loader.exec_module(sim)

MEETING = ("Olá Ana, obrigado por vires. Pedro, consegues ter o site pronto até sexta? "
           "Sim, eu trato do site.")


def a_note(**kw) -> Note:
    d = dict(title="Lançamento do site", kind="reuniao", summary="Combinaram o lançamento.",
             participants=[{"name": "Ana", "evidence": "explicit"}, {"name": "Pedro", "evidence": "explicit"}],
             key_points=[{"text": "O Pedro trata do site.", "speaker": "Pedro", "speaker_inferred": True}],
             decisions=["Lançar na sexta."],
             tasks=[{"text": "Preparar o site", "owner": "Pedro", "owner_inferred": True, "due": "sexta"},
                    {"text": "Rever textos", "owner": None, "owner_inferred": True, "due": None}],
             open_questions=[], tags=["site", "Lançamento"])
    d.update(kw)
    return Note.model_validate(d)


class FakeTranscriber:
    def transcribe(self, path):
        return MEETING


class FakeSummarizer:
    def __init__(self):
        self.calls, self.fail, self.invalid = [], 0, 0

    def summarize(self, transcript, context=""):
        self.calls.append((transcript, context))
        if self.fail:
            self.fail -= 1
            raise ConnectionRefusedError("ollama down")
        if self.invalid:
            self.invalid -= 1
            raise InvalidAnswer("not json")
        return a_note()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    monkeypatch.setenv("DASHBOARD_PASSWORD", DASH[1])
    monkeypatch.setenv("WHISPER_HOST", "whisper.invalid")
    fs = FakeSummarizer()
    app = create_app(Settings(), FakeTranscriber(), start_worker=False, summarizer=fs)
    return TestClient(app, headers={"Accept-Language": "pt-PT"}), app, fs, tmp_path


def upload(client, rec_id, seconds=0.5, recorded_at="1797355769"):
    data = sim.make_wav(seconds)
    h = {**AUTH, "X-Content-SHA256": hashlib.sha256(data).hexdigest(), "X-Recorded-At": recorded_at}
    assert client.put(f"/api/v1/recordings/{rec_id}", content=data, headers=h).status_code == 201


def process(app):
    while app.state.worker.run_once():
        pass


# --- pipeline -------------------------------------------------------------------

def test_transcribe_then_summarise_then_export(env):
    client, app, fs, tmp = env
    upload(client, "m1")
    w = app.state.worker
    assert w.run_once() and app.state.db.get("m1")["status"] == "transcribed"
    assert w.run_once()
    rec = client.get("/api/v1/recordings/m1", headers=AUTH).json()
    assert rec["status"] == "done" and rec["title"] == "Lançamento do site" and rec["kind"] == "reuniao"
    assert rec["note"]["tags"] == ["site", "lançamento"]  # normalised
    assert "segunda-feira" in fs.calls[0][1] or "feira" in fs.calls[0][1] or "Gravação" in fs.calls[0][1]
    md = list((tmp / "notes").rglob("*.md"))
    assert len(md) == 1 and md[0].name.endswith("Lançamento do site.md")
    text = md[0].read_text()
    assert "## Tarefas" in text and "- [ ] Preparar o site — Pedro (provável), prazo: sexta" in text
    assert "## Transcrição" in text and MEETING in text
    tasks = client.get("/api/v1/tasks", headers=AUTH).json()
    assert [t["text"] for t in tasks] == ["Preparar o site", "Rever textos"]
    assert tasks[0]["owner"] == "Pedro" and tasks[0]["owner_inferred"] is True
    assert "Pedro (provável)" in client.get("/tasks", auth=DASH).text


def test_ollama_down_keeps_transcript_and_retries(env):
    client, app, fs, _ = env
    upload(client, "m2")
    fs.fail = 1
    w = app.state.worker
    w.run_once()  # transcribed
    w.run_once()  # summary fails
    rec = app.state.db.get("m2")
    assert rec["status"] == "transcribed" and rec["transcript"] == MEETING
    assert "ollama down" in rec["error"] and rec["next_attempt_at"] > 0
    assert not w.run_once()  # backoff
    app.state.db.update("m2", next_attempt_at=0)
    assert w.run_once() and app.state.db.get("m2")["status"] == "done"
    assert len(fs.calls) == 2


def test_repeated_invalid_answers_end_in_error_but_keep_transcript(env):
    client, app, fs, _ = env
    upload(client, "m3")
    fs.invalid = 99
    w = app.state.worker
    w.run_once()
    for _ in range(5):
        app.state.db.update("m3", next_attempt_at=0)
        w.run_once()
    rec = app.state.db.get("m3")
    assert rec["status"] == "error" and rec["transcript"] == MEETING
    assert len(fs.calls) == 3


def test_restart_during_summary_resumes_without_retranscribing(env, tmp_path):
    client, app, fs, _ = env
    upload(client, "m4")
    app.state.worker.run_once()
    app.state.db.update("m4", status="summarizing")  # crash mid-summary
    assert app.state.db.requeue_interrupted() == 1
    assert app.state.db.get("m4")["status"] == "transcribed"


def test_without_ollama_notes_stop_at_transcribed(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    monkeypatch.setenv("WHISPER_HOST", "whisper.invalid")
    monkeypatch.delenv("OLLAMA_URL", raising=False)
    app = create_app(Settings(), FakeTranscriber(), start_worker=False)
    client = TestClient(app, headers={"Accept-Language": "pt-PT"})
    upload(client, "n1")
    process(app)
    assert app.state.db.get("n1")["status"] == "transcribed"
    assert list((tmp_path / "notes").rglob("*.md"))  # exported with the transcript only


def test_resummarise_keeps_ticked_tasks(env):
    client, app, fs, _ = env
    upload(client, "m5")
    process(app)
    t = client.get("/api/v1/tasks", headers=AUTH).json()[0]
    assert client.post(f"/api/v1/tasks/{t['id']}/done", headers=AUTH).json()["done"] is True
    assert client.post("/api/v1/recordings/m5/retry?stage=summary", headers=AUTH).json()["status"] == "transcribed"
    process(app)
    assert len(fs.calls) == 2
    open_now = [x["text"] for x in client.get("/api/v1/tasks", headers=AUTH).json()]
    assert open_now == ["Rever textos"]
    md = next((app.state.settings.notes_dir).rglob("*.md")).read_text()
    assert "- [x] Preparar o site" in md


def test_delete_removes_everything(env):
    client, app, _, tmp = env
    upload(client, "m6")
    process(app)
    assert client.delete("/api/v1/recordings/m6", headers=AUTH).status_code == 204
    assert app.state.db.get("m6") is None
    assert not (tmp / "audio" / "m6.wav").exists()
    assert not list((tmp / "notes").rglob("*.md"))
    assert client.get("/api/v1/tasks", headers=AUTH).json() == []
    assert client.delete("/api/v1/recordings/m6", headers=AUTH).status_code == 404


def test_markdown_edited_elsewhere_is_left_alone(env):
    """A notes app or Obsidian reading the same folder owns a file once it edits it."""
    client, app, fs, tmp = env
    upload(client, "e1")
    process(app)
    md = next((tmp / "notes").rglob("*.md"))
    md.write_text(md.read_text() + "\nMy own lines.\n")
    assert client.post("/api/v1/recordings/e1/retry?stage=summary", headers=AUTH).status_code == 200
    process(app)
    assert len(fs.calls) == 2
    assert md.read_text().endswith("My own lines.\n")  # not overwritten
    assert "deixou de ser atualizado" in client.get("/notes/e1", auth=DASH).text
    assert client.delete("/api/v1/recordings/e1", headers=AUTH).status_code == 204
    assert md.exists()  # deleting the note keeps the edited file


def test_markdown_moved_elsewhere_is_not_written_again(env):
    client, app, _fs, tmp = env
    upload(client, "e2")
    process(app)
    md = next((tmp / "notes").rglob("*.md"))
    moved = tmp / "notes" / "Elsewhere" / md.name
    moved.parent.mkdir()
    md.rename(moved)
    client.post("/api/v1/recordings/e2/retry?stage=summary", headers=AUTH)
    process(app)
    assert [p.name for p in (tmp / "notes").rglob("*.md")] == [md.name]  # no second copy
    assert client.get("/notes/e2.md", auth=DASH).status_code == 404
    assert "Markdown</button>" not in client.get("/notes/e2", auth=DASH).text


def test_unedited_markdown_follows_the_note(env):
    client, app, _fs, tmp = env
    upload(client, "e3")
    process(app)
    t = client.get("/api/v1/tasks", headers=AUTH).json()[0]
    client.post(f"/api/v1/tasks/{t['id']}/done", headers=AUTH)
    assert "- [x] Preparar o site" in next((tmp / "notes").rglob("*.md")).read_text()
    r = client.get("/notes/e3.md", auth=DASH)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")


# --- dashboard ------------------------------------------------------------------

def test_dashboard_uses_its_own_password(env):
    client, app, *_ = env
    assert client.get("/", auth=("x", TOKEN)).status_code == 401
    upload(client, "d1")
    process(app)
    r = client.get("/", auth=DASH)
    assert r.status_code == 200 and "Lançamento do site" in r.text
    assert "Lançamento do site" in client.get("/?q=site", auth=DASH).text
    assert "Lançamento do site" not in client.get("/?q=inexistente", auth=DASH).text
    page = client.get("/notes/d1", auth=DASH).text
    assert "Preparar o site" in page and "(provável)" in page and "Apagar" in page
    assert "Preparar o site" in client.get("/tasks", auth=DASH).text
    assert client.get("/notes/d1/audio", auth=DASH).status_code == 200
    assert client.get("/notes/d1.md", auth=DASH).status_code == 200


def test_dashboard_refuses_cross_site_posts(env):
    client, app, *_ = env
    upload(client, "d2")
    process(app)
    r = client.post("/notes/d2/delete", auth=DASH, headers={"Origin": "http://evil.example"},
                    follow_redirects=False)
    assert r.status_code == 403 and app.state.db.get("d2")
    r = client.post("/notes/d2/delete", auth=DASH, follow_redirects=False)  # no Origin/Referer
    assert r.status_code == 403
    r = client.post("/notes/d2/delete", auth=DASH, headers=SAME_SITE, follow_redirects=False)
    assert r.status_code == 303 and app.state.db.get("d2") is None


def test_dashboard_toggle_task_and_redo(env):
    client, app, fs, _ = env
    upload(client, "d3")
    process(app)
    tid = client.get("/api/v1/tasks", headers=AUTH).json()[0]["id"]
    r = client.post(f"/tasks/{tid}/toggle", auth=DASH, headers=SAME_SITE, follow_redirects=False)
    assert r.status_code == 303
    assert len(client.get("/api/v1/tasks", headers=AUTH).json()) == 1
    r = client.post("/notes/d3/redo", auth=DASH, headers=SAME_SITE, data={"stage": "transcript"},
                    follow_redirects=False)
    assert r.status_code == 303 and app.state.db.get("d3")["status"] == "queued"


def test_dashboard_escapes_html(env):
    client, app, fs, _ = env
    fs.summarize = lambda t, c="": a_note(title="<script>alert(1)</script>")
    upload(client, "x1")
    process(app)
    assert "<script>alert(1)" not in client.get("/", auth=DASH).text
    assert "&lt;script&gt;" in client.get("/notes/x1", auth=DASH).text


# --- llm helpers ----------------------------------------------------------------

def test_invented_names_are_dropped():
    n = drop_invented_names(a_note(participants=[{"name": "Ana", "evidence": "explicit"},
                                                 {"name": "Joaquim", "evidence": "inferred"}],
                                   tasks=[{"text": "x", "owner": "Marta", "owner_inferred": True}]),
                            "Olá ANA, tudo bem? O Pedro faz isso.")
    assert [p.name for p in n.participants] == ["Ana"]
    assert n.tasks[0].owner is None
    assert n.key_points[0].speaker == "Pedro"


def test_accents_and_case_do_not_matter_for_names():
    n = drop_invented_names(a_note(participants=[{"name": "Inês", "evidence": "explicit"}]),
                            "a ines ligou")
    assert [p.name for p in n.participants] == ["Inês"]


def test_split_transcript_respects_limit_and_sentences():
    text = " ".join(f"Frase número {i} sobre o projeto." for i in range(500))
    parts = split_transcript(text, 1000)
    assert len(parts) > 10 and all(len(p) <= 1000 for p in parts)
    assert all(p.endswith(".") for p in parts)
    assert " ".join(parts) == text
    assert all(len(p) <= 100 for p in split_transcript("a" * 450, 100))  # no punctuation at all


class FakeOllama(BaseHTTPRequestHandler):
    answers: list = []
    requests: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.requests.append(body)
        content = FakeOllama.answers.pop(0)
        out = json.dumps({"message": {"content": content}, "prompt_eval_count": 100, "eval_count": 50}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture
def ollama():
    srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeOllama.answers, FakeOllama.requests = [], []
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_client_request_and_one_retry(ollama):
    good = a_note().model_dump_json()
    FakeOllama.answers = ['{"title": "sem resto"}', good]
    n = OllamaClient(ollama, "m", 16384).summarize(MEETING)
    assert n.title == "Lançamento do site"
    req = FakeOllama.requests[0]
    assert req["stream"] is False and req["think"] is False and req["keep_alive"] == -1
    assert req["options"]["num_ctx"] == 16384 and req["format"]["type"] == "object"
    assert "$defs" not in json.dumps(req["format"])
    assert len(FakeOllama.requests) == 2

    FakeOllama.answers = ["nope", "still nope"]
    with pytest.raises(InvalidAnswer):
        OllamaClient(ollama, "m", 16384).summarize(MEETING)


def test_long_transcript_is_summarised_in_parts(ollama):
    c = OllamaClient(ollama, "m", 16384)
    text = " ".join(["A Ana falou do site e o Pedro tratou do orçamento."] * 1500)  # ~77k chars
    n_parts = len(split_transcript(text, c.max_chars))
    assert n_parts >= 2
    FakeOllama.answers = [a_note().model_dump_json()] * (n_parts + 1)
    n = c.summarize(text, "Gravação de teste.")
    assert n.title == "Lançamento do site"
    assert len(FakeOllama.requests) == n_parts + 1
    assert "Resultados parciais" in FakeOllama.requests[-1]["messages"][1]["content"]
    assert all(len(r["messages"][1]["content"]) < c.max_chars + 200 for r in FakeOllama.requests[:-1])


def test_empty_transcript_needs_no_model():
    n = OllamaClient("http://unused.invalid", "m", 16384).summarize("  ")
    assert n.kind == "outro" and "sem fala" in n.title.lower()


def test_markdown_file_name_is_safe():
    assert markdown.slug('a/b\\c:d*e?"f<g>h|i#j') == "abcdefghij"
    assert markdown.slug("   ") == "nota"


def test_split_keeps_segment_lines():
    text = "Olá a todos.\nBom dia.\nVamos começar. Primeiro ponto."
    assert split_transcript(text, 1000) == [text]
    parts = split_transcript(text, 20)
    assert parts[0] == "Olá a todos." and all(len(p) <= 20 for p in parts)
