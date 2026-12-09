"""Cliente de fila de arquivos: outro agente responde no lugar do modelo (ponto 6).

Permite que qualquer orquestrador dirija o coder sem chave de API: um agente de outro
produto, um script com modelo local, uma equipe humana. É o mesmo mecanismo do handoff da
synesis-skill, agora no próprio coder. Implementa o `InjectedClient` de `api.py`.

Protocolo (versão `queue/1`), numa pasta escolhida pelo orquestrador:

1. Rode um modo com `client=QueueClient(pasta)`. Cada chamada ao modelo sem resposta grava
   `requests/<id>.md` (legível, com SYSTEM/USER e o esquema JSON quando houver) e
   `requests/<id>.json` (`{"id", "protocol", "kind", "messages", "schema", "correction"}`) e
   levanta `PendingRequest`. O modo registra a tarefa como falha nesta passada (é a pausa
   esperada, não um erro) e segue para as outras.
2. O orquestrador responde cada pedido gravando a resposta CRUA em `responses/<id>.txt`:
   para `kind` `json`, um objeto JSON que segue o esquema; para `text` e `fix`, o texto que as
   mensagens pedem. Sem cercas de markdown, sem comentário.
3. Rode o modo de novo com a mesma pasta. As respostas existentes são usadas; o parser, o
   validador e o montador do coder rodam como numa chamada de API. Repita até não haver
   pendências (`client.pending` vazio).

O `id` é um hash de tudo o que determina a resposta (protocolo, tipo, mensagens, esquema,
correção): uma resposta nunca é aplicada a outro pedido. Respostas que sobram (por exemplo,
de um pedido de texto livre feito antes de a resposta JSON existir) aparecem em
`unused_responses()` e são inofensivas. Os tokens não são contados (`usage` fica em zero) e o
teto de custo (`budget.py`) não se aplica: a fila não chama modelo.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, List, Optional

from synesis_coder.token_usage import TokenUsage

PROTOCOL = "queue/1"


class PendingRequest(RuntimeError):
    """Pedido gravado na fila, ainda sem resposta (`args[0]` é o id)."""


def request_id(kind: str, messages: List[dict], schema: Optional[dict], correction: bool) -> str:
    payload = {"protocol": PROTOCOL, "kind": kind, "messages": messages, "schema": schema,
               "correction": bool(correction)}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _render(rid: str, kind: str, messages: List[dict], schema: Optional[dict]) -> str:
    parts = [f"# Synesis coder request `{rid}`", "",
             "You are the language model inside a synesis-coder run. Answer this request exactly "
             "as an API model would: follow the SYSTEM text and the messages, use only the source "
             "text they contain, and add no commentary."]
    parts.append("Your answer must be ONE JSON object that conforms to the JSON SCHEMA below. No "
                 "markdown fences, no text before or after it." if schema is not None
                 else "Your answer is plain text in the format the messages ask for.")
    parts += [f"Write the raw answer to `responses/{rid}.txt` in the queue folder.", ""]
    for m in messages:
        parts += [f"## {str(m.get('role', 'user')).upper()}", "", str(m.get("content", "")), ""]
    if schema is not None:
        parts += ["## JSON SCHEMA", "", "```json", json.dumps(schema, ensure_ascii=False, indent=2), "```"]
    return "\n".join(parts) + "\n"


def _task_key() -> Optional[int]:
    try:
        task = asyncio.current_task()
    except RuntimeError:
        return None
    return id(task) if task is not None else None


class QueueClient:
    """`InjectedClient` que transforma cada chamada ao modelo num pedido de arquivo."""

    backend = "queue"
    _api_url = ""

    def __init__(self, queue_dir: Path, model: str = "queue-answerer", recorder: Any = None):
        self.queue_dir = Path(queue_dir)
        self.req = self.queue_dir / "requests"
        self.resp = self.queue_dir / "responses"
        self.req.mkdir(parents=True, exist_ok=True)
        self.resp.mkdir(parents=True, exist_ok=True)
        self.model = model
        self.recorder = recorder
        self.usage = TokenUsage()
        self.pending: set = set()
        self.used: set = set()
        # tarefa assíncrona -> id do pedido JSON dela ainda SEM resposta
        self._json_pending: dict = {}

    # --- protocolo ---------------------------------------------------------------------
    def _answer(self, kind: str, messages: List[dict], schema: Optional[dict], correction: bool) -> str:
        rid = request_id(kind, messages, schema, correction)
        path = self.resp / f"{rid}.txt"
        task = _task_key()
        if path.exists():
            self.used.add(rid)
            self.pending.discard(rid)  # respondido: deixa de estar pendente nesta instância
            if kind == "json" and task is not None and self._json_pending.get(task) == rid:
                # JSON respondido: se a resposta for inválida, o texto livre é legítimo
                del self._json_pending[task]
            return path.read_text(encoding="utf-8")
        waiting = self._json_pending.get(task) if task is not None else None
        if kind == "text" and waiting is not None and waiting in self.pending:
            # O coder cai para texto livre, na mesma tarefa, quando a chamada JSON falha. Um
            # pedido JSON apenas sem resposta não é falha: não perguntar duas vezes. A pendência
            # aponta para o pedido JSON, que existe em `requests/` (2ª revisão de 2026-12-09).
            raise PendingRequest(waiting)
        if kind == "json" and task is not None:
            self._json_pending[task] = rid
        self.pending.add(rid)
        jpath = self.req / f"{rid}.json"
        if not jpath.exists():
            jpath.write_text(json.dumps({"id": rid, "protocol": PROTOCOL, "kind": kind, "messages": messages,
                                         "schema": schema, "correction": correction},
                                        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (self.req / f"{rid}.md").write_text(_render(rid, kind, messages, schema), encoding="utf-8",
                                                newline="\n")
        raise PendingRequest(rid)

    def pending_requests(self) -> List[Path]:
        """Arquivos `.md` dos pedidos sem resposta desta passada."""
        return sorted(self.req / f"{rid}.md" for rid in self.pending)

    def unused_responses(self) -> List[str]:
        return sorted(p.stem for p in self.resp.glob("*.txt") if p.stem not in self.used)

    # --- InjectedClient ------------------------------------------------------------------
    def supports_json_schema(self) -> bool:
        return True

    def thinking_label(self, want_thinking: bool = False) -> str:
        return ""

    def call_json(self, messages, schema, temperature=None, max_tokens=0, correction=False):
        from synesis_coder.llm_client import _parse_json_response

        return _parse_json_response(self._answer("json", messages, schema, correction))

    async def call_json_async(self, messages, schema, temperature=None, max_tokens=0, context=None,
                              correction=False):
        return self.call_json(messages, schema, correction=correction)

    def call(self, messages, temperature=None, max_tokens=0, thinking=True, thinking_budget=None):
        return self._answer("text", messages, None, False)

    async def call_async(self, messages, temperature=None, max_tokens=0, thinking=True,
                         thinking_budget=None, context=None):
        return self.call(messages)

    def fix(self, previous_output, errors, temperature=0.2, max_tokens=0, system=None, schema=None,
            generation_messages=None, **_: Any):
        from synesis_coder.llm_client import LLMClient

        msgs = LLMClient._build_fix_messages(previous_output, errors, system,
                                             generation_messages=generation_messages)
        return self._answer("fix", msgs, schema, True)

    async def fix_async(self, previous_output, errors, temperature=0.2, max_tokens=0, context=None,
                        system=None, schema=None, generation_messages=None, **_: Any):
        return self.fix(previous_output, errors, system=system, schema=schema,
                        generation_messages=generation_messages)
