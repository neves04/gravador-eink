"""Turns a transcript into a structured note with the external Ollama server.

- One JSON-Schema-constrained /api/chat call per note (format=schema, think=false).
- The answer is validated with Pydantic; an invalid answer is retried once.
- Transcripts too long for the context window (meetings over ~1 h) are summarised in
  consecutive parts and the partial results merged in a final call.
- Names are never invented: a participant, speaker or task owner whose name does not
  occur in the transcript is dropped (the model is also told so).
"""
import json
import logging
import re
import unicodedata
import urllib.error
import urllib.request
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

log = logging.getLogger("llm")

KINDS = ("nota", "reuniao", "chamada", "ideia", "lista", "outro")


class Participant(BaseModel):
    name: str
    # explicit: the person is named as present/speaking; inferred: deduced from context
    evidence: Literal["explicit", "inferred"]


class KeyPoint(BaseModel):
    text: str
    speaker: str | None = None        # who said it, if it can be told from the content
    speaker_inferred: bool = True     # true when deduced rather than stated


class Task(BaseModel):
    text: str
    owner: str | None = None
    owner_inferred: bool = True
    due: str | None = None            # as said, e.g. "sexta-feira", "até ao fim do mês"


class Note(BaseModel):
    title: str = Field(max_length=200)
    kind: Literal[KINDS]
    summary: str
    participants: list[Participant] = []
    key_points: list[KeyPoint] = []
    decisions: list[str] = []
    tasks: list[Task] = []
    open_questions: list[str] = []
    tags: list[str] = []

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = " ".join(v.split()).strip(" .")
        if not v:
            raise ValueError("empty title")
        return v[:80]

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        out = []
        for t in v:
            t = re.sub(r"\s+", "-", t.strip().lstrip("#").lower())
            if t and t not in out:
                out.append(t)
        return out[:8]


SYSTEM = """És um assistente que organiza notas de voz e gravações de reuniões e chamadas.
Recebes a transcrição automática (Whisper) de uma gravação, em português de Portugal.
A transcrição não indica quem está a falar e pode ter erros de reconhecimento.

Responde apenas com JSON que siga o esquema dado, sempre em português europeu:
- title: título curto e concreto (máximo 8 palavras), sem ponto final.
- kind: "reuniao" ou "chamada" se houver várias pessoas a conversar; "nota" para um
  lembrete ou pensamento de uma só pessoa; "ideia", "lista" ou "outro" quando se aplicar.
- summary: resumo fiel em 1 a 5 frases (mais, só para reuniões longas).
- participants: pessoas que participam na conversa. evidence "explicit" quando o nome é
  dito diretamente a quem fala ou por quem fala ("Olá, <nome>", "Sou o <nome>"); "inferred"
  quando se deduz pelo contexto.
- key_points: ideias principais que NÃO sejam já decisões nem tarefas (não repitas).
  speaker só quando o conteúdo permite saber quem disse; speaker_inferred true quando é
  uma dedução.
- decisions: só escolhas que o grupo fez ("a mudança é dia 17"). Quem faz o quê NÃO é
  uma decisão: vai só para tasks. O que ficou para decidir mais tarde vai para
  open_questions. Normalmente há poucas decisões, ou nenhuma.
- tasks: ações a fazer. owner é quem fica responsável, só se for dito ou claramente
  deduzível ("<nome>, tratas tu disso?" "Sim, eu trato." -> owner <nome>, owner_inferred
  true). due é o prazo tal como foi dito, ou null.
- open_questions: assuntos que ficaram por resolver.
- tags: 1 a 5 palavras-chave em minúsculas.

Como deduzir quem fala (a transcrição não separa as vozes):
- Quem é tratado pelo nome ("<nome>, podes...?") é normalmente quem fala a seguir.
- Numa conversa a dois as falas alternam: quem responde a um pedido ("Essas estão
  comigo", "Eu trato disso") é a outra pessoa, não quem pediu.
- Quem cumprimenta, apresenta os assuntos e distribui tarefas costuma ser a mesma
  pessoa ao longo da reunião (quem conduz). Se alguém trata essa pessoa pelo nome
  ("Bom dia, <nome>"), ficas a saber o nome dela.
- O género gramatical ajuda: "obrigada", "eu própria", "cansada" indicam uma mulher;
  "obrigado", "eu próprio" um homem. Não atribuas a um homem uma frase dita no
  feminino, nem o contrário.
- Só atribuis uma frase ou tarefa a alguém com uma pista concreta: o nome dito
  imediatamente antes (pergunta dirigida a essa pessoa) ou depois ("Obrigado, <nome>"),
  ou o género gramatical quando só uma pessoa encaixa. "Eu posso fazer isso" logo a
  seguir a uma pergunta para o grupo NÃO tem pista: owner null.
- Na dúvida entre duas pessoas, usa null. Um null correto vale mais do que um nome errado.

Regras:
- NUNCA inventes nomes, factos, datas ou tarefas. Usa só nomes que aparecem na
  transcrição. <nome> nestas instruções é um marcador, não uma pessoa. Se não souberes quem disse ou quem faz, usa null.
- Listas vazias quando não houver nada (uma nota curta normalmente não tem decisions).
- Não copies a transcrição; resume."""

MERGE = """Recebes os resultados parciais (JSON) de partes consecutivas da MESMA gravação,
por ordem. Junta-os num único resultado com o mesmo esquema: um só título, um resumo da
gravação inteira, participantes sem repetições, e as decisões, tarefas e questões de
todas as partes sem duplicados. Uma questão em aberto numa parte que é esclarecida ou
resolvida noutra parte deixa de estar em aberto. Não acrescentes nada que não esteja
nos resultados parciais, nem nomes que lá não apareçam."""


def _inline_refs(schema: dict) -> dict:
    """Ollama's grammar converter is happiest without $ref: inline $defs."""
    defs = schema.pop("$defs", {})

    def walk(o):
        if isinstance(o, dict):
            if "$ref" in o:
                return walk(dict(defs[o["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o
    return walk(schema)


NOTE_SCHEMA = _inline_refs(Note.model_json_schema())


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def drop_invented_names(note: Note, transcript: str) -> Note:
    """Removes names that never occur in the transcript (case and accents ignored)."""
    text = _fold(transcript)

    def known(name: str | None) -> bool:
        if not name:
            return False
        words = [w for w in re.findall(r"\w+", _fold(name)) if len(w) > 1]
        return bool(words) and all(re.search(rf"\b{re.escape(w)}\b", text) for w in words)

    note.participants = [p for p in note.participants if known(p.name)]
    seen = set()
    note.participants = [p for p in note.participants
                         if not (_fold(p.name) in seen or seen.add(_fold(p.name)))]
    for k in note.key_points:
        if not known(k.speaker):
            k.speaker, k.speaker_inferred = None, True
    for t in note.tasks:
        if not known(t.owner):
            t.owner, t.owner_inferred = None, True
    return note


def split_transcript(text: str, max_chars: int) -> list[str]:
    """Splits at line or sentence boundaries into parts of at most ~max_chars,
    keeping the line breaks (segment hints) inside each part."""
    tokens = re.split(r"(\n|(?<=[.!?…])[ \t]+)", text.strip())
    units = [(tokens[i], "\n" if i and tokens[i - 1] == "\n" else " ")
             for i in range(0, len(tokens), 2) if tokens[i]]
    parts, cur = [], ""
    for u, sep in units:
        while len(u) > max_chars:  # one enormous "sentence" (no punctuation)
            cut = u.rfind(" ", 0, max_chars)
            cut = cut if cut > 0 else max_chars
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(u[:cut])
            u = u[cut:].lstrip()
        if cur and len(cur) + 1 + len(u) > max_chars:
            parts.append(cur)
            cur = u
        else:
            cur = f"{cur}{sep}{u}" if cur else u
    if cur:
        parts.append(cur)
    return parts


class InvalidAnswer(Exception):
    """The model answered twice with something that does not fit the schema."""


class OllamaClient:
    # Portuguese runs at roughly 3–4 characters per token; leave room for the
    # instructions (~1k tokens) and the answer (up to ~3k tokens).
    CHARS_PER_TOKEN = 3.0
    RESERVED_TOKENS = 4500

    def __init__(self, url: str, model: str, num_ctx: int, timeout_s: float = 600):
        self.url, self.model, self.num_ctx, self.timeout = url.rstrip("/"), model, num_ctx, timeout_s

    @property
    def max_chars(self) -> int:
        return int((self.num_ctx - self.RESERVED_TOKENS) * self.CHARS_PER_TOKEN)

    def _chat(self, system: str, user: str) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,
            "keep_alive": -1,           # the model stays loaded (shared GPU, no reloads)
            "format": NOTE_SCHEMA,
            # num_ctx must stay the server's configured value, or Ollama reloads the model.
            "options": {"num_ctx": self.num_ctx, "temperature": 0},
        }
        req = urllib.request.Request(f"{self.url}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            ans = json.load(r)
        log.info("ollama: %s prompt tokens, %s answer tokens, %.1f s",
                 ans.get("prompt_eval_count"), ans.get("eval_count"),
                 (ans.get("total_duration") or 0) / 1e9)
        if (ans.get("prompt_eval_count") or 0) + (ans.get("eval_count") or 0) >= self.num_ctx:
            log.warning("ollama: context window full, the answer may be cut")
        return ans["message"]["content"]

    def _ask(self, system: str, user: str) -> Note:
        last = None
        for attempt in (1, 2):  # one retry on an invalid answer
            raw = self._chat(system, user)
            try:
                return Note.model_validate_json(raw)
            except ValidationError as e:
                last = e
                log.warning("ollama: invalid answer (attempt %d): %s", attempt,
                            str(e).replace("\n", " ")[:300])
        raise InvalidAnswer(str(last)[:500])

    def summarize(self, transcript: str, context: str = "") -> Note:
        transcript = " ".join(transcript.split())
        if not transcript.strip():
            return Note(title="Gravação sem fala", kind="outro",
                        summary="Não foi reconhecida fala nesta gravação.")
        head = f"{context}\n\n" if context else ""
        parts = split_transcript(transcript, self.max_chars)
        if len(parts) == 1:
            note = self._ask(SYSTEM, f"{head}Transcrição:\n{transcript}")
        else:
            log.info("ollama: long transcript (%d chars), %d parts", len(transcript), len(parts))
            partial = []
            for i, p in enumerate(parts, 1):
                n = self._ask(SYSTEM, f"{head}Parte {i} de {len(parts)} da transcrição:\n{p}")
                partial.append(n.model_dump())
            note = self._ask(SYSTEM + "\n\n" + MERGE,
                             f"{head}Resultados parciais:\n"
                             + json.dumps(partial, ensure_ascii=False))
        return drop_invented_names(note, transcript)


# Network problems and server errors are worth retrying later.
TRANSIENT = (urllib.error.URLError, TimeoutError, ConnectionError, OSError)
