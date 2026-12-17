"""Every interface string has a translation, with the same {placeholders}."""
import ast
import re
import string
from pathlib import Path

from app import i18n, layout, markdown

APP = Path(__file__).resolve().parent.parent / "app"
# Calls whose first string argument is a message id translated later with _().
INDIRECT_CALLS = {"BadImage", "setup_form", "ValueError", "MediaError", "fail"}


def _first_str(call: ast.Call, skip_request: bool) -> str | None:
    args = call.args[1:] if skip_request else call.args
    if args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
        return args[0].value
    return None


def msgids() -> set[str]:
    found = set()
    for path in APP.glob("*.py"):
        if path.name == "i18n.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if isinstance(f, ast.Call):  # auth.tr(request)("...") or translator(lang)("...")
                inner = f.func
                inner_name = inner.attr if isinstance(inner, ast.Attribute) else getattr(inner, "id", "")
                name = "_" if inner_name in ("tr", "translator") else ""
            if name == "_":
                s = _first_str(node, False)
            elif name in INDIRECT_CALLS:
                s = _first_str(node, name in ("setup_form", "fail"))  # fail(status, msg)
                if name == "ValueError" and path.name != "runtime.py":
                    s = None
            else:
                continue
            if s:
                found.add(s)
    found |= {label for _k, _h, label in layout.NAV}
    found |= set(markdown.KIND_LABEL.values())
    found |= {"queued", "transcribing", "transcribed", "summarizing", "done", "error"}
    return found


def fields(s: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


def test_every_string_is_translated():
    ids = msgids()
    assert len(ids) > 100
    for lang, catalog in i18n.CATALOGS.items():
        if lang == "en":
            continue
        missing = sorted(ids - catalog.keys())
        assert not missing, f"{lang}: missing translations: {missing}"
        for k, v in catalog.items():
            assert fields(k) == fields(v), f"{lang}: placeholders differ in {k!r}"


def test_no_unused_translations():
    unused = sorted(i18n.CATALOGS["pt"].keys() - msgids())
    assert not unused, f"unused catalog entries: {unused}"


def test_accept_language():
    assert i18n.from_accept_language("pt-PT,pt;q=0.9,en;q=0.8") == "pt"
    assert i18n.from_accept_language("en-GB,en;q=0.9,pt;q=0.8") == "en"
    assert i18n.from_accept_language("de-DE,pt;q=0.5") == "pt"
    assert i18n.from_accept_language("de-DE") == "en"
    assert i18n.from_accept_language(None) == "en"
    assert i18n.normalize("pt_BR") == "pt" and i18n.normalize("xx") == ""


def test_translator_formats():
    _ = i18n.translator("pt")
    assert _("{n} min ago", n=5) == "há 5 min"
    assert i18n.translator("en")("{n} min ago", n=5) == "5 min ago"
    assert re.fullmatch(r"Untranslated \{x\}", i18n.translator("pt")("Untranslated {x}"))


def test_markdown_and_prompt_follow_summary_language(monkeypatch):
    import json
    from app import llm
    note = {"title": "Plan", "kind": "reuniao", "summary": "S.", "participants": [], "key_points": [],
            "decisions": ["D"], "tasks": [{"text": "T", "owner": None, "owner_inferred": True, "due": "Fri"}],
            "open_questions": [], "tags": []}
    rec = {"id": "r1", "received_at": 0, "recorded_at": 0, "duration_s": 5, "transcript": "x",
           "note_json": json.dumps(note)}
    en = markdown.render(rec, "UTC", lang="en")
    assert "## Summary" in en and "*Meeting ·" in en and "due: Fri" in en
    pt = markdown.render(rec, "UTC", lang="pt")
    assert "## Resumo" in pt and "*Reunião ·" in pt and "prazo: Fri" in pt

    seen = []
    c = llm.OllamaClient("http://x", "m", 16384, lang="en")
    monkeypatch.setattr(c, "_chat", lambda system, user: seen.append((system, user)) or json.dumps(note))
    c.summarize("hello there")
    assert "always in English" in seen[0][0] and seen[0][1].startswith("Transcript:")
    assert c.summarize("  ").title == "Recording without speech"
    assert llm.OllamaClient("http://x", "m", 16384, lang="pt").lang == "pt"
