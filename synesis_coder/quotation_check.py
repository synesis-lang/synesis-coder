"""Conferência do trecho DENTRO do laço de correção (K5, Estudo_Pacote §3).

`anchor_check` confere o trecho depois, na CLI. Um trecho que não está na fonte só
era pego fora do laço, quando já não dava para pedir correção ao modelo. Aqui a
mesma conferência roda dentro de `validate_and_fix`: o trecho que falha vira um
pedido de correção, como qualquer erro de validação.

São duas conferências, porque respondem a perguntas diferentes:

- **na fonte:** os caracteres do trecho estão no texto que o modelo leu? (a mesma
  comparação do `anchor`, normalizada por padrão e exata com `literal`);
- **sem título colado:** o trecho termina num título de seção da fonte? Um título
  logo depois do parágrafo continua sendo substring literal da fonte, então só a
  primeira conferência NÃO o pega (rodada v3 dos procedimentos).

Determinístico e sem chamada ao modelo, exceto a correção que o laço já faria.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

from synesis_coder.anchor_check import NOT_FOUND, check_quotations

# Título de seção em Markdown: `#` a `######`, com texto.
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
# Um título de uma ou duas letras pode ser parte comum de uma frase.
_MIN_HEADING_CHARS = 4


@dataclass(frozen=True)
class QuotationCheck:
    """O que o laço precisa para conferir o trecho de um bloco.

    `sources` mapeia bibref -> texto que o modelo leu (o pedaço do documento).
    """

    sources: dict[str, str]
    fields: list[str]
    literal: bool = False
    headings: bool = True


@dataclass(frozen=True)
class QuotationProblem:
    bibref: str
    line: int
    field: str
    excerpt: str
    kind: str  # "not_found" | "heading"
    heading: Optional[str] = None


def _flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", ""}


def quotation_check_enabled() -> bool:
    """`SYNESIS_CODER_QUOTE_CHECK=0` desliga a conferência no laço."""
    return _flag("SYNESIS_CODER_QUOTE_CHECK", True)


def build_quotation_check(ctx: dict, bibref: str, source_text: str) -> Optional[QuotationCheck]:
    """Conferência para um bloco do documento, ou None se não houver o que conferir.

    Os campos são os QUOTATION do template (pelo TIPO, nunca pelo nome).
    """
    if not quotation_check_enabled() or not source_text:
        return None
    fields = [
        name for name, spec in (ctx.get("item_fields") or {}).items()
        if getattr(getattr(spec, "type", None), "name", None) == "QUOTATION"
    ]
    if not fields:
        return None
    return QuotationCheck(
        sources={bibref: source_text},
        fields=fields,
        literal=_flag("SYNESIS_CODER_QUOTE_LITERAL", False),
        headings=_flag("SYNESIS_CODER_QUOTE_HEADINGS", True),
    )


def source_headings(source: str) -> list[str]:
    """Textos dos títulos Markdown da fonte (sem os `#`)."""
    found = []
    for match in _HEADING.finditer(source or ""):
        text = match.group(1).strip()
        if len(text) >= _MIN_HEADING_CHARS:
            found.append(text)
    return found


def glued_heading(excerpt: str, source: str) -> Optional[str]:
    """O título da fonte colado ao FIM do trecho, ou None.

    Só conta quando o título vem depois de texto do próprio trecho (separado por
    espaço): um trecho que é só o título não está colado a nada.
    """
    text = (excerpt or "").rstrip()
    for heading in source_headings(source):
        if len(text) > len(heading) and text.endswith(heading):
            before = text[: -len(heading)]
            if before[-1:].isspace():
                return heading
    return None


def quotation_problems(output: str, check: Optional[QuotationCheck]) -> list[QuotationProblem]:
    """Trechos do bloco que não estão na fonte ou terminam num título dela.

    Trecho sem fonte (`unverifiable`) não é defeito da saída do modelo e não conta.
    """
    if check is None or not output:
        return []
    problems: list[QuotationProblem] = []
    for r in check_quotations(output, "", check.fields, sources=check.sources, literal=check.literal):
        if r.status == NOT_FOUND:
            problems.append(QuotationProblem(r.bibref, r.line, r.field, r.excerpt, "not_found"))
        elif check.headings:
            heading = glued_heading(r.excerpt, check.sources.get(r.bibref, ""))
            if heading:
                problems.append(
                    QuotationProblem(r.bibref, r.line, r.field, r.excerpt, "heading", heading)
                )
    return problems


def _shown(text: str, limit: int = 160) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def quotation_diagnostics(problems: list[QuotationProblem]) -> str:
    """Diagnóstico enviado ao modelo de correção, no formato dos erros do compilador."""
    lines = ["=== ERRORS ==="]
    for p in problems:
        if p.kind == "heading":
            lines.append(
                f"ITEM @{p.bibref} (line {p.line}): the `{p.field}` excerpt ends with the section "
                f"heading \"{p.heading}\", which is not part of the passage.\n"
                f"  Excerpt: {_shown(p.excerpt)!r}\n"
                f"  End the excerpt at the end of the last sentence of the passage."
            )
        else:
            lines.append(
                f"ITEM @{p.bibref} (line {p.line}): the `{p.field}` excerpt is not in the source text.\n"
                f"  Excerpt: {_shown(p.excerpt)!r}\n"
                f"  Copy the passage exactly as written in the source, whole sentences, "
                f"without rewording, summarising or joining separate passages."
            )
        lines.append("")
    return "\n".join(lines)


__all__ = [
    "QuotationCheck",
    "QuotationProblem",
    "build_quotation_check",
    "glued_heading",
    "quotation_check_enabled",
    "quotation_diagnostics",
    "quotation_problems",
    "source_headings",
]
