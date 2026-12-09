"""Verificação na extração (`--verify`, frente C, 0.16.0): triagem, crítico e reparo.

Depois que uma referência é extraída e validada pelo compilador, cada ITEM passa por uma
TRIAGEM determinística (sem modelo). Só os ITEMs suspeitos vão ao crítico, e o reparo
reaproveita o laço do `refine`:

- **Triagem** (pelo tipo dos campos no template, nunca pelo nome):
  - ancoragem: o valor de cada campo QUOTATION não é localizado no texto-fonte;
  - conceito novo: um conceito de CHAIN ou CODE não existe na lista de conceitos do projeto;
  - rótulo fora do trecho: o valor CURTO de um campo TEXT (até `SHORT_TEXT_WORDS` palavras,
    um nome ou rótulo, não prosa) não tem nenhuma palavra distintiva nos campos QUOTATION
    do mesmo ITEM. "Aparecer" é tolerante: basta o início (`LABEL_PREFIX` letras) de uma
    palavra distintiva do rótulo, sem acento e sem caixa; palavras genéricas do campo (as
    que estão em `GENERIC_WORD_SHARE` dos rótulos distintos, como "teoria") não contam e
    são aprendidas das anotações do projeto, não fixadas no código.
    Só vale para os campos TEXT que o PRÓPRIO PROJETO mostra serem rótulos do trecho
    (`literal_text_fields`): nas anotações já existentes, ao menos `LITERAL_MIN_ITEMS` ITEMs
    com valor curto, e em pelo menos `LITERAL_MIN_RATE` deles o rótulo aparece no trecho.
    O tipo TEXT sozinho não diz isso. Medido em 2026-12-08: `theories_mobilized` do face85,
    71% (538 ITEMs; o resto é sobretudo nome normalizado em outra língua, sigla ou teoria
    inferida); `condition` do Social Acceptance 2.0, 33% (1.023 ITEMs; rótulos analíticos
    como "study scope"), que sem o filtro mandaria quase todo ITEM ao crítico. O limiar foi
    calibrado nesses dois projetos apenas. Projeto sem anotações: nenhum campo TEXT é
    checado. A comparação de texto não distingue erro de normalização legítima; por isso
    a triagem só levanta a suspeita, e o crítico julga pelas GUIDELINES do campo.
- **Crítico**: o modelo de crítica (`SYNESIS_CODER_CRITIQUE_MODEL`, pode ser outro provedor)
  dá a nota de divergência do ITEM suspeito. Falha ou nota ilegível = inconclusivo (A1).
- **Reparo**: com nota no limiar ou acima, o gerador refaz o ITEM inteiro com o diagnóstico,
  até `rounds` vezes. A candidata é validada pelo compilador e julgada pelo crítico sem saber
  que é a nova; só substitui a anterior se compilar e tiver nota estritamente menor. Esgotado
  o orçamento, fica a melhor versão julgada.

Fora da triagem, por decisão (2026-12-08): coerência entre MEMO e CHAIN. Comparar palavras
do memo com os nomes dos conceitos supõe um estilo de escrita que nenhum template garante;
medido nas anotações do Sonnet, marcava 32% (Social Acceptance 2.0) a 38% (face85) dos
ITEMs, quase sempre por paráfrase. O crítico já recebe memo, cadeia e GUIDELINES e julga
o sentido.

Limite: o texto-fonte do reparo é o resumo do `.bib` (modo `abstract`); por isso o `--verify`
vale só para o `abstract`. Preferência do crítico não é acerto: a decisão de adotar o
`--verify` como padrão depende de uma comparação cega, julgada pelo pesquisador.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from synesis_coder.evidence import locate_excerpt
from synesis_coder.identity import concept_key

logger = logging.getLogger(__name__)

DEFAULT_THRESHOLD = 0.20
DEFAULT_ROUNDS = 2
SHORT_TEXT_WORDS = 8  # acima disso o valor TEXT é prosa, não rótulo: fica fora da checagem
LITERAL_MIN_ITEMS = 20  # evidência mínima no projeto para tratar um campo TEXT como literal
LITERAL_MIN_RATE = 0.60  # fração dos ITEMs em que o rótulo aparece no trecho
LABEL_PREFIX = 5  # letras iniciais comparadas (flexão: "marxiana" ~ "marxista")
GENERIC_WORD_SHARE = 0.05  # palavra presente em 5% dos rótulos distintos do campo = genérica

_ITEM_RE = re.compile(r"^ITEM\s+@\S+.*?^END ITEM", re.MULTILINE | re.DOTALL)


def _types(ctx: dict) -> Dict[str, str]:
    return {k: getattr(getattr(v, "type", None), "name", "") for k, v in (ctx.get("item_fields") or {}).items()}


def _values(block: str, name: str) -> List[str]:
    """Valores de um campo num bloco (com linhas de continuação)."""
    out: List[str] = []
    cur: Optional[int] = None
    for line in block.splitlines():
        m = re.match(r"^\s{4}([A-Za-z_]\w*):\s*(.*)$", line)
        if m:
            cur = None
            if m.group(1) == name:
                out.append(m.group(2).strip())
                cur = len(out) - 1
        elif cur is not None and line.strip() and not line.strip().startswith("END"):
            out[cur] += " " + line.strip()
    return out


def _norm(s: str) -> str:
    """Minúsculas, sem acentos, aspas tipográficas e espaços repetidos."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[\"'“”‘’«»]", " ", s.casefold())
    return re.sub(r"\s+", " ", s).strip()


def _short_labels(block: str, types: Dict[str, str], name: str) -> Tuple[str, List[str]]:
    """(trecho normalizado do ITEM, rótulos curtos do campo `name`)."""
    excerpt = _norm(" ".join(v for n, t in types.items() if t == "QUOTATION" for v in _values(block, n)))
    parts: List[str] = []
    for v in _values(block, name):
        if v and len(v.split()) <= SHORT_TEXT_WORDS:
            parts += [x.strip() for x in re.split(r"[,;]", v) if x.strip()]
    return excerpt, parts


def _words(s: str) -> List[str]:
    return [w for w in re.split(r"[^0-9a-z]+", _norm(s)) if len(w) > 3]


def _label_in(label: str, excerpt: str, generic: frozenset = frozenset()) -> bool:
    """O rótulo aparece no trecho: alguma palavra distintiva, pelo início, ou o rótulo inteiro."""
    if _norm(label) in excerpt:
        return True
    words = [w for w in _words(label) if w not in generic] or _words(label)
    if not words:
        return True  # rótulo só com palavras curtas: nada a comparar
    excerpt_words = set(re.split(r"[^0-9a-z]+", excerpt))
    return any(e.startswith(w[:LABEL_PREFIX]) for w in words for e in excerpt_words)


def _labels_outside(block: str, types: Dict[str, str],
                    fields: Optional[Dict[str, frozenset]] = None) -> List[str]:
    """Rótulos curtos de campos TEXT que não aparecem nos trechos (QUOTATION) do ITEM.

    `fields`: {campo: palavras genéricas} dos campos a checar; None = todos os TEXT.
    """
    out: List[str] = []
    for name, t in types.items():
        if t != "TEXT" or (fields is not None and name not in fields):
            continue
        generic = (fields or {}).get(name, frozenset())
        excerpt, parts = _short_labels(block, types, name)
        if not excerpt:
            continue
        for part in parts:
            if not _label_in(part, excerpt, generic):
                out.append(f"label outside excerpt: `{name}: {part}` does not appear in the excerpt")
    return out


def literal_text_fields(ctx: dict) -> Dict[str, Tuple[int, float, frozenset]]:
    """Campos TEXT de ITEM que o projeto usa como rótulo do trecho.

    Mede nas anotações já carregadas (`annotation_contents`): para cada campo TEXT, aprende
    as palavras genéricas dos rótulos e mede a fração dos ITEMs (com valor curto) em que
    todos os rótulos aparecem no trecho. Devolve {campo: (ITEMs medidos, fração, genéricas)}
    só dos que passam `LITERAL_MIN_ITEMS` e `LITERAL_MIN_RATE`.
    """
    types = _types(ctx)
    text_fields = [n for n, t in types.items() if t == "TEXT"]
    if not text_fields or "QUOTATION" not in types.values():
        return {}
    rows: Dict[str, List[Tuple[str, List[str]]]] = {n: [] for n in text_fields}
    for content in (ctx.get("annotation_contents") or {}).values():
        for m in _ITEM_RE.finditer(content or ""):
            for name in text_fields:
                excerpt, parts = _short_labels(m.group(0), types, name)
                if excerpt and parts:
                    rows[name].append((excerpt, parts))
    out: Dict[str, Tuple[int, float, frozenset]] = {}
    for name, rs in rows.items():
        if len(rs) < LITERAL_MIN_ITEMS:
            continue
        labels = {_norm(p) for _, ps in rs for p in ps}
        df: Dict[str, int] = {}
        for label in labels:
            for w in set(_words(label)):
                df[w] = df.get(w, 0) + 1
        generic = frozenset(w for w, n in df.items() if n / len(labels) >= GENERIC_WORD_SHARE)
        rate = sum(all(_label_in(p, ex, generic) for p in ps) for ex, ps in rs) / len(rs)
        if rate >= LITERAL_MIN_RATE:
            out[name] = (len(rs), rate, generic)
    return out


def _concepts(value: str, ftype: str) -> List[str]:
    if ftype == "CHAIN":
        return [p.strip() for p in value.split("->")][0::2]
    return [v.strip() for v in value.split(",") if v.strip()]


def triage(block: str, ctx: dict, source_text: Optional[str], known: set,
           literal_fields: Optional[Any] = None) -> List[str]:
    """Suspeitas de um ITEM. Lista vazia = sem suspeita (aceito sem crítico).

    `literal_fields`: campos TEXT checados como rótulo do trecho, como {campo: palavras
    genéricas} (`literal_text_fields`) ou um conjunto de nomes (sem palavras genéricas);
    None ou vazio = nenhum.
    """
    types = _types(ctx)
    out: List[str] = []
    for name, t in types.items():
        if t == "QUOTATION" and source_text:
            for v in _values(block, name):
                if locate_excerpt(source_text, v) is None:
                    out.append(f"anchoring: `{name}` not found in the source")
    for name, t in types.items():
        if t not in ("CHAIN", "CODE"):
            continue
        for v in _values(block, name):
            for c in _concepts(v, t):
                if known and concept_key(c) not in known:
                    out.append(f"new concept: `{c}` is not in the project's concept list")
    if literal_fields:
        fields = (dict(literal_fields) if isinstance(literal_fields, dict)
                  else {n: frozenset() for n in literal_fields})
        out += _labels_outside(block, types, fields)
    return list(dict.fromkeys(out))


@dataclass
class Verifier:
    """Configuração e contagens do `--verify` de uma execução."""

    critic: Any
    generator: Any
    threshold: float = DEFAULT_THRESHOLD
    rounds: int = DEFAULT_ROUNDS
    stats: Dict[str, int] = field(default_factory=lambda: {
        "items": 0, "suspects": 0, "repaired": 0, "kept": 0, "unresolved": 0, "inconclusive": 0})
    per_ref: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    _literal: Optional[Dict[str, frozenset]] = field(default=None, repr=False)

    def _literal_fields(self, ctx: dict) -> Dict[str, frozenset]:
        """Campos TEXT literais do projeto, medidos uma vez por execução (log com a evidência)."""
        if self._literal is None:
            measured = literal_text_fields(ctx)
            self._literal = {name: generic for name, (_, _, generic) in measured.items()}
            for name, (n, rate, _) in measured.items():
                logger.info("--verify: TEXT field %r checked as an excerpt label "
                            "(%d existing ITEMs, %.0f%% inside the excerpt)", name, n, rate * 100)
        return self._literal

    @property
    def critic_shares_generator(self) -> bool:
        """O crítico é o próprio cliente da extração (tokens já contados no gerador)."""
        return self.critic is self.generator

    def critic_usage(self) -> Optional[Any]:
        """Acumulador de tokens do crítico, ou None (cliente sem `usage` ou o mesmo do gerador)."""
        if self.critic_shares_generator:
            return None
        usage = getattr(self.critic, "usage", None)
        from synesis_coder.token_usage import TokenUsage

        return usage if isinstance(usage, TokenUsage) else None

    async def verify(self, syn: str, bibref: str, ctx: dict, source_text: Optional[str]
                     ) -> Tuple[str, Dict[str, Any]]:
        """Verifica os ITEMs de uma referência. Devolve o texto (com reparos) e o resumo."""
        from synesis_coder.modes.refine_mode import _refine_single_item

        known = {concept_key(c) for c in (ctx.get("code_index") or {}).get("codes", [])}
        literal = self._literal_fields(ctx)
        summary: Dict[str, Any] = {"items": 0, "suspects": 0, "repaired": 0, "kept": 0,
                                   "unresolved": 0, "inconclusive": 0, "notes": []}
        blocks = list(_ITEM_RE.finditer(syn))
        replacements: List[Tuple[int, int, str]] = []
        semaphore = asyncio.Semaphore(1)
        for m in blocks:
            block = m.group(0)
            summary["items"] += 1
            suspicions = triage(block, ctx, source_text, known, literal)
            if not suspicions:
                continue
            summary["suspects"] += 1
            why = " + ".join(suspicions)
            res = await _refine_single_item(
                block, bibref, ctx, self.critic, self.generator, semaphore,
                suspicion_threshold=self.threshold, max_iter=self.rounds, thinking_budget=0,
            )
            if res.inconclusive:
                summary["inconclusive"] += 1
                summary["notes"].append(f"inconclusive: {why}")
            elif res.improved:
                summary["repaired"] += 1
                replacements.append((m.start(), m.end(), res.final_block.strip()))
                summary["notes"].append(
                    f"repaired ({res.initial_score:.2f} -> {res.final_score:.2f}): {why}")
            else:
                summary["kept"] += 1
                score = res.initial_score
                # Mantido COM nota no limiar ou acima: o crítico diverge e nenhuma candidata
                # melhorou. Não é aprovação; vai para a leitura do pesquisador.
                if score is not None and score >= self.threshold:
                    summary["unresolved"] += 1
                summary["notes"].append(
                    f"kept ({'n/a' if score is None else f'{score:.2f}'}): {why}")
        for k in ("items", "suspects", "repaired", "kept", "unresolved", "inconclusive"):
            self.stats[k] += summary[k]
        for start, end, new in reversed(replacements):
            syn = syn[:start] + new + syn[end:]
        return syn, summary
