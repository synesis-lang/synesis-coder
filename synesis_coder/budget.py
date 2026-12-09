"""Teto de tokens e de custo de uma execução (ponto 4 do Estudo_Coder_Nativo_para_Agentes).

Um agente (ou o servidor MCP) que dispara execuções pagas precisa de um limite. Antes de cada
chamada nova ao modelo, `LLMClient` chama `check()`: com o teto atingido, a chamada não
começa e levanta `BudgetExceeded` (erro C040). A tarefa termina sem resultado e fica
pendente; o comando em lote sai com o código 3 e pode ser retomado (`--resume`).

Configuração (ambiente; a CLI define as mesmas variáveis com `--budget-tokens`/`--budget-cost`).
Nomes distintos de `SYNESIS_CODER_MAX_TOKENS`/`--max-tokens`, que já significam o limite de
SAÍDA por chamada:

- `SYNESIS_CODER_BUDGET_TOKENS`: soma de entrada (com cache) e saída de todos os clientes da
  execução — gerador, correções, crítico do `--verify`.
- `SYNESIS_CODER_BUDGET_COST`: em US$, com `SYNESIS_CODER_PRICE_IN` e `SYNESIS_CODER_PRICE_OUT`
  (US$ por milhão de tokens). O coder não conhece preços; sem eles o teto em US$ é recusado.
  Cache conta pelo preço de entrada (estimativa conservadora).

Escopo: a execução começa em `start_run()` (chamado por `RunReport.start`); fora de uma
execução em lote, conta desde o início do processo. Limite conhecido: com chamadas
concorrentes, as que já estavam em voo terminam, e o gasto pode passar do teto em até N
chamadas (N = concorrência). Clientes injetados (handoff) não são contados: não têm custo.
"""

from __future__ import annotations

import os
import threading
import weakref
from typing import Any, Dict, Optional, Tuple

from synesis_coder.errors import BudgetExceeded, CoderError

ENV_TOKENS = "SYNESIS_CODER_BUDGET_TOKENS"
ENV_COST = "SYNESIS_CODER_BUDGET_COST"
ENV_PRICE_IN = "SYNESIS_CODER_PRICE_IN"
ENV_PRICE_OUT = "SYNESIS_CODER_PRICE_OUT"

_lock = threading.RLock()  # reentrante: o callback da referência fraca pode disparar sob a trava
# id -> referência fraca: TokenUsage é dataclass com igualdade (não entra em set/WeakSet)
_usages: Dict[int, "weakref.ref[Any]"] = {}
_baseline: Dict[int, Tuple[int, int]] = {}


def register(usage: Any) -> None:
    """Acumulador de tokens de um cliente que conta para o teto (feito em `LLMClient.__init__`)."""
    key = id(usage)

    def _gone(_ref: Any, key: int = key) -> None:
        with _lock:
            _usages.pop(key, None)
            _baseline.pop(key, None)

    with _lock:
        _usages[key] = weakref.ref(usage, _gone)


def _alive() -> list:
    return [u for u in (r() for r in list(_usages.values())) if u is not None]


def _num(name: str, kind=float) -> Optional[float]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        value: float = kind(raw)
        return value
    except ValueError:
        raise CoderError(f"{name}={raw!r} is not a number", code="C003")


def limits() -> Dict[str, Optional[float]]:
    return {"max_tokens": _num(ENV_TOKENS, int), "max_cost": _num(ENV_COST),
            "price_in": _num(ENV_PRICE_IN), "price_out": _num(ENV_PRICE_OUT)}


def start_run() -> None:
    """Zera a contagem da execução: o que foi gasto antes não conta para o teto desta."""
    with _lock:
        _baseline.clear()
        for u in _alive():
            _baseline[id(u)] = (u.total_prompt_tokens, u.output_tokens)


def used() -> Tuple[int, int]:
    """(tokens de entrada com cache, tokens de saída) desde `start_run()`."""
    tin = tout = 0
    with _lock:
        for u in _alive():
            b_in, b_out = _baseline.get(id(u), (0, 0))
            tin += max(0, u.total_prompt_tokens - b_in)
            tout += max(0, u.output_tokens - b_out)
    return tin, tout


def state() -> Optional[Dict[str, Any]]:
    """Estado do teto para o resumo da execução; None quando nenhum teto foi definido."""
    lim = limits()
    if lim["max_tokens"] is None and lim["max_cost"] is None:
        return None
    tin, tout = used()
    out: Dict[str, Any] = {"max_tokens": lim["max_tokens"], "max_cost": lim["max_cost"],
                           "used_tokens": tin + tout}
    if lim["price_in"] is not None and lim["price_out"] is not None:
        out["used_cost"] = round((tin * lim["price_in"] + tout * lim["price_out"]) / 1e6, 6)
    out["exceeded"] = _exceeded(lim, tin, tout) is not None
    return out


def _exceeded(lim: Dict[str, Optional[float]], tin: int, tout: int) -> Optional[str]:
    if lim["max_tokens"] is not None and tin + tout >= lim["max_tokens"]:
        return f"token budget reached: {tin + tout:,} of {int(lim['max_tokens']):,} tokens used"
    if lim["max_cost"] is not None:
        if lim["price_in"] is None or lim["price_out"] is None:
            raise CoderError(f"{ENV_COST} needs {ENV_PRICE_IN} and {ENV_PRICE_OUT} (US$ per million tokens)",
                             code="C003")
        cost = (tin * lim["price_in"] + tout * lim["price_out"]) / 1e6
        if cost >= lim["max_cost"]:
            return f"cost budget reached: US$ {cost:.4f} of US$ {lim['max_cost']:.4f} used"
    return None


def check() -> None:
    """Antes de uma chamada nova ao modelo: levanta `BudgetExceeded` se o teto foi atingido."""
    lim = limits()
    if lim["max_tokens"] is None and lim["max_cost"] is None:
        return
    tin, tout = used()
    reason = _exceeded(lim, tin, tout)
    if reason:
        raise BudgetExceeded(reason, details={"used_input_tokens": tin, "used_output_tokens": tout})
