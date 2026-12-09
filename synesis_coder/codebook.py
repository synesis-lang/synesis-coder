"""Codebook interno: fichas montadas na memória a partir das anotações já gravadas.

Ao anotar à mão, o pesquisador mantém um codebook: cada código com o sentido em que foi
usado e exemplos de dados. O coder monta o equivalente automaticamente, a cada carregamento
do projeto, só com o que está nos `.syn` do disco. Sem arquivo, sem modelo e sem estado: os
mesmos `.syn` dão sempre as mesmas fichas. Correções do pesquisador nas anotações entram na
próxima execução. Entre lotes do mesmo comando, o projeto é recarregado e as fichas incluem
as anotações recém-gravadas.

Duas seções, só nos prompts de EXTRAÇÃO (o crítico não as recebe):

- **Fichas de conceito**: para os conceitos mais usados (nós de CHAIN e valores de CODE),
  nome, usos, fontes e um trecho em que o conceito foi aplicado. **Sem as cadeias**: na
  bateria de 2026-12-08, o modelo copiava o padrão `X -> INFLUENCES -> conceito_central` e
  introduzia o conceito em trechos que não o sustentavam.
- **Exemplos de lista fechada**: para cada relação de CHAIN e cada valor de ENUMERATED/ORDERED
  de ITEM, o MESMO número de exemplos por valor, de referências distintas, sem frequência,
  para não empurrar o modelo para o valor majoritário. Valor de campo que acompanha a cadeia
  (BUNDLE) vem com a cadeia da mesma posição.

Genérico pelo TIPO dos campos do template; nenhum nome de campo fixo. Determinístico: arquivos
em ordem alfabética, escolha por hash md5 estável, nunca iteração de `set`.

A referência que está sendo codificada nunca aparece nas fichas: cada modo informa as
referências do lote (`exclude`), e os ITEMs delas ficam fora dos exemplos e das contagens. Sem
isso, ao recodificar uma fonte já anotada (campanha da Skill, `--overwrite`), a ficha mostraria
o trecho e o conceito da anotação anterior dela, e o modelo a copiaria.

Configuração: `SYNESIS_CODER_CODEBOOK` — `0`/`off` desliga; um número define quantas fichas de
conceito no máximo (padrão `DEFAULT_MAX_CARDS`).

Estudo e medição: synesis-planning/synesis-coder/Estudo_Ficha_por_Conceito.md (Rev. 3).
"""

from __future__ import annotations

import hashlib
import os
import re
from collections import Counter, defaultdict
from typing import Dict, Iterator, List, Optional, Tuple

DEFAULT_MAX_CARDS = 200
EXAMPLES_PER_VALUE = 2
EXCERPT_CHARS = 180
ENV = "SYNESIS_CODER_CODEBOOK"

CARDS_HEADER = (
    "CONCEPT CARDS (how the most used existing concepts were applied in this project; "
    "reuse a concept only when the passage has the same meaning as its examples):"
)
EXAMPLES_HEADER = "    Examples from this project (same number per value; not a frequency):"

_ITEM_RE = re.compile(r"^ITEM\s+@(\S+).*?^END ITEM", re.M | re.S)
_FIELD_RE = re.compile(r"^\s{4}([A-Za-z_]\w*):\s*(.*)$")
_CACHE_KEY = "_codebook"
_EXCLUDE_KEY = "codebook_exclude"


def exclude(ctx: dict, refs) -> None:
    """Referências que o modo vai codificar agora: ficam fora das fichas deste lote."""
    ctx[_EXCLUDE_KEY] = frozenset(str(r).lstrip("@").strip() for r in refs)


def max_cards() -> int:
    """Quantas fichas de conceito; 0 = codebook desligado."""
    raw = os.environ.get(ENV, "").strip().lower()
    if raw in ("0", "off", "false", "no"):
        return 0
    if raw.isdigit():
        return int(raw)
    return DEFAULT_MAX_CARDS


def _values(block: str, name: str) -> List[str]:
    """Valores de um campo num bloco, com linhas de continuação; ignora comentários."""
    out: List[str] = []
    cur: Optional[int] = None
    for line in block.splitlines():
        m = _FIELD_RE.match(line)
        if m:
            cur = None
            if m.group(1) == name:
                out.append(m.group(2).strip())
                cur = len(out) - 1
        elif cur is not None and line.strip() and not line.strip().startswith(("END", "#")):
            out[cur] += " " + line.strip()
    return out


def _cut(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= EXCERPT_CHARS else text[:EXCERPT_CHARS].rstrip() + "…"


def _key(*parts: str) -> str:
    """Ordem pseudoaleatória estável entre execuções (não usa hash() do Python)."""
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()


def _types(ctx: dict) -> Dict[str, str]:
    return {k: getattr(getattr(v, "type", None), "name", "") for k, v in (ctx.get("item_fields") or {}).items()}


def _items(ctx: dict) -> Iterator[Tuple[str, str, list, list, list]]:
    """(bibref, trecho, [triplas], [(campo, valor, cadeia|None)], [códigos]) por ITEM, em ordem fixa."""
    t = _types(ctx)
    quote = [n for n, ty in t.items() if ty == "QUOTATION"]
    chains = [n for n, ty in t.items() if ty == "CHAIN"]
    codes = [n for n, ty in t.items() if ty == "CODE"]
    closed = [n for n, ty in t.items() if ty in ("ENUMERATED", "ORDERED")]
    contents = ctx.get("annotation_contents") or {}
    skip = ctx.get(_EXCLUDE_KEY) or frozenset()
    for key in sorted(contents, key=str):
        for m in _ITEM_RE.finditer(contents[key] or ""):
            if m.group(1).lstrip("@") in skip:
                continue  # a referência em codificação não serve de exemplo a si mesma
            b = m.group(0)
            ex = " ".join(v for q in quote for v in _values(b, q))
            triples = []
            for cf in chains:
                for v in _values(b, cf):
                    p = [x.strip() for x in v.split("->")]
                    triples += [(p[i], p[i + 1], p[i + 2]) for i in range(0, len(p) - 2, 2)]
            chain_vals = _values(b, chains[0]) if chains else []
            vals = []
            for f in closed:
                vs = _values(b, f)
                if len(vs) == 1 and len(chain_vals) <= 1:
                    vals.append((f, vs[0], chain_vals[0] if chain_vals else None))
                elif vs and len(vs) == len(chain_vals):
                    vals += [(f, v, c) for v, c in zip(vs, chain_vals)]
                elif len(vs) == 1:
                    vals.append((f, vs[0], None))
            cods = [c.strip() for cf in codes for v in _values(b, cf) for c in v.split(",") if c.strip()]
            yield m.group(1), ex, triples, vals, cods


def concept_cards(ctx: dict, limit: int) -> str:
    """Seção de fichas dos `limit` conceitos mais usados; "" sem conceitos ou com limit 0."""
    if limit <= 0:
        return ""
    uses: Counter = Counter()
    sources: Dict[str, set] = defaultdict(set)
    tri: Dict[str, Counter] = defaultdict(Counter)
    first_ex: Dict[Tuple[str, str], str] = {}
    code_ex: Dict[str, str] = {}
    for ref, ex, triples, _, cods in _items(ctx):
        for a, r, c in triples:
            for k in (a, c):
                uses[k] += 1
                sources[k].add(ref)
                tri[k][f"{a} -> {r} -> {c}"] += 1
                first_ex.setdefault((k, f"{a} -> {r} -> {c}"), ex)
        for k in cods:
            uses[k] += 1
            sources[k].add(ref)
            code_ex.setdefault(k, ex)
    if not uses:
        return ""
    lines = [CARDS_HEADER]
    for k in sorted(uses, key=lambda k: (-uses[k], k))[:limit]:
        lines.append(f"- {k} ({uses[k]} uses, {len(sources[k])} sources)")
        if tri[k]:
            # o trecho vem da cadeia mais comum do conceito; a cadeia em si NÃO vai ao prompt
            common = sorted(tri[k].items(), key=lambda x: (-x[1], x[0]))[0][0]
            ex = first_ex.get((k, common), "")
        else:
            ex = code_ex.get(k, "")
        if ex:
            lines.append(f'    example: "{_cut(ex)}"')
    return "\n".join(lines)


def closed_list_examples(ctx: dict, per_value: int = EXAMPLES_PER_VALUE) -> Dict[str, str]:
    """{campo: texto} com exemplos equilibrados por relação de CHAIN e por valor de lista fechada."""
    t = _types(ctx)
    specs = ctx.get("item_fields") or {}
    chain_fields = [n for n, ty in t.items() if ty == "CHAIN"]
    rel_c: Dict[str, list] = defaultdict(list)
    val_c: Dict[str, Dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for ref, ex, triples, vals, _ in _items(ctx):
        if not ex:
            continue
        for a, r, c in triples:
            rel_c[r].append((_key(r, ref, a, c), ref, f'"{_cut(ex)}" ({a} -> {r} -> {c})'))
        for f, v, chain in vals:
            txt = f'"{_cut(ex)}"' + (f" ({chain})" if chain else "")
            val_c[f][v].append((_key(f, v, ref, chain or ""), ref, txt))

    def pick(cands: list) -> List[str]:
        out, seen = [], set()
        for _, ref, txt in sorted(cands):
            if ref in seen:
                continue
            out.append(txt)
            seen.add(ref)
            if len(out) == per_value:
                break
        return out

    out: Dict[str, str] = {}
    for cf in chain_fields[:1]:  # as triplas não guardam o campo; com 2+ CHAIN, só o primeiro
        rels = getattr(specs[cf], "relations", None)
        names = list(rels.keys()) if isinstance(rels, dict) else list(rels or [])
        lines = [EXAMPLES_HEADER] + [f"      {r}: {e}" for r in names for e in pick(rel_c.get(r, []))]
        if len(lines) > 1:
            out[cf] = "\n".join(lines)
    for f, spec in specs.items():
        if t.get(f) not in ("ENUMERATED", "ORDERED") or not getattr(spec, "values", None):
            continue
        lines = [EXAMPLES_HEADER]
        for val in spec.values:
            label = f"{val.index}" if getattr(val, "index", -1) >= 0 else val.label
            cands = val_c[f].get(label, []) or val_c[f].get(val.label, [])
            lines += [f"      {label}: {e}" for e in pick(cands)]
        if len(lines) > 1:
            out[f] = "\n".join(lines)
    return out


def for_prompt(ctx: dict) -> Tuple[str, Dict[str, str]]:
    """(seção de fichas, exemplos por campo) para os prompts de extração, calculados uma vez por ctx.

    O ctx é recriado a cada `load_project`, então o cache vale por carregamento.
    """
    cached = ctx.get(_CACHE_KEY)
    limit = max_cards()
    skip = ctx.get(_EXCLUDE_KEY) or frozenset()
    if cached is not None and cached[0] == (limit, skip):
        return cached[1], cached[2]
    if limit <= 0:
        result: Tuple[str, Dict[str, str]] = ("", {})
    else:
        result = (concept_cards(ctx, limit), closed_list_examples(ctx))
    ctx[_CACHE_KEY] = ((limit, skip), result[0], result[1])
    return result
