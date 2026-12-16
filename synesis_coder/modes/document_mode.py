"""Modo document: codificação de documento longo com chunking e deduplicação.

Processa arquivos .txt ou .md que representam documentos longos (entrevistas,
artigos, capítulos). Divide o texto em chunks com overlap, processa cada chunk
de forma assíncrona e combina os resultados deduplicando ITEMs repetidos.

Fluxo:
    1. load_project() → ctx
    2. read_document() → texto completo
    3. split_into_chunks(texto, chunk_size, overlap) → chunks
    4. Para cada chunk (assíncrono, concorrente):
        a. build_document_prompt(ctx, bibref, chunk, i, n) → messages
        b. LLMClient.call_async(messages) → raw_syn
        c. validate_and_fix_async(raw_syn, ctx, llm_client) → (items_syn, ok)
    5. build_source_block(ctx, bibref) → source_syn  [chamada LLM separada]
    6. merge_and_dedup(all_items) → combined_items
    7. gravar source_syn + combined_items em output

Deduplicação (R1 do plano):
    - Por normalização de conceitos (lowercase, strip), nunca por similaridade
    - CHAINs são duplicatas somente se (A, REL, B) idêntico após normalização
    - ITEM inteiro: duplicata se todos os campos relevantes coincidem
    - Em caso de dúvida, preservar (melhor duplicata que perda)

Chunking:
    - Modo semântico (padrão para docs com ≥2 cabeçalhos Markdown ATX):
        agrupa seções por cabeçalho respeitando chunk_size como teto;
        seções grandes subdividem-se com o cabeçalho replicado como prefixo.
    - Modo size-based (fallback para texto corrido sem estrutura):
        divisão por parágrafos (\\n\\n), com fallback por frases.
    - chunk_size em caracteres (padrão: ~12000 chars ≈ 3000 tokens)
    - overlap em caracteres (padrão: ~2400 chars ≈ 600 tokens)
    - Chunks nunca cortam no meio de uma sentença (ambos os modos)
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple

import synesis

from synesis_coder import codebook
from synesis_coder.block_assembler import (
    absence_line,
    absence_reason,
    assemble_items,
    assemble_source,
)
from synesis_coder.concept_index import (
    concepts_from_item_blocks,
    has_open_term_fields,
    refresh_every,
    with_concepts,
)
from synesis_coder.debug_log import DebugRecorder, now_human
from synesis_coder.excerpt_overlap import find_overlaps, summarize_overlaps
from synesis_coder.llm_client import LLMClient
from synesis_coder.progress import BatchProgress
from synesis_coder.project_loader import assert_bibref_known, bibliography_kwargs, load_project
from synesis_coder.prompt_builder import (
    build_document_prompt,
    build_document_source_values_prompt,
    build_document_values_prompt,
    describe_field,
)
from synesis_coder.quotation_check import build_quotation_check
from synesis_coder.run_state import RunReport, summary_line
from synesis_coder.runtime_info import runtime_banner, warn_schema_fallbacks
from synesis_coder.schema_builder import build_item_schema, build_source_schema
from synesis_coder.synonym_reuse import swap_in_text
from synesis_coder.synr_io import safe_write_output
from synesis_coder.text_cleaner import clean_document
from synesis_coder.validator import (
    _extract_item_blocks,
    _has_structural_errors,
    _strip_markdown_fences,
    make_json_fix_async,
    split_valid_items,
    until_kwargs,
    validate_and_fix_async,
)

logger = logging.getLogger(__name__)


class ChunkBlocks(list):
    """ITEMs aceitos de um pedaço, com os que ficaram de fora (aceitação parcial).

    É uma lista comum para quem só lê os ITEMs aceitos; `dropped` guarda os ITEMs
    inválidos de um pedaço em que os outros foram aceitos (K4): vão para o `.rejected`.
    """

    def __init__(self, blocks=(), dropped=(), swaps=()):
        super().__init__(blocks)
        self.dropped: List[str] = list(dropped)
        self.swaps: list = list(swaps)  # conceitos trocados pelo preferido (K6)

# Tamanho padrão do chunk e overlap em caracteres
# ~12000 chars ≈ 3000 tokens (margem conservadora para documentos longos)
DEFAULT_CHUNK_SIZE = 12_000
DEFAULT_OVERLAP = 2_400


def _human_chars(n: int) -> str:
    """Formata contagem de caracteres de forma compacta: 94298 → '94k'."""
    if n >= 1000:
        return f"{n / 1000:.0f}k"
    return str(n)


# Regex para cabeçalhos ATX Markdown (# … ######)
_ATX_HEADER = re.compile(r"^(#{1,6})\s+\S", re.MULTILINE)


# ---------------------------------------------------------------------------
# Leitura do documento
# ---------------------------------------------------------------------------


def read_document(input_path: Path) -> str:
    """Lê o documento de entrada (.txt ou .md).

    Args:
        input_path: Caminho para o arquivo.

    Returns:
        Conteúdo do arquivo como string.

    Raises:
        FileNotFoundError: Se o arquivo não existir.
        ValueError: Se o arquivo estiver vazio.
    """
    input_path = Path(input_path).resolve()
    if not input_path.exists():
        raise FileNotFoundError(f"Document not found: {input_path}")

    text = input_path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Document is empty: {input_path}")

    return text


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------


def split_into_chunks(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> List[str]:
    """Divide o texto em chunks com overlap, preservando fronteiras de parágrafo.

    Estratégia:
    1. Tenta dividir por parágrafos (\\n\\n)
    2. Se um parágrafo exceder chunk_size, divide por sentenças
    3. Overlap é adicionado no início de cada chunk (exceto o primeiro)

    Args:
        text: Texto completo do documento.
        chunk_size: Tamanho máximo de cada chunk em caracteres.
        overlap: Tamanho do overlap entre chunks consecutivos em caracteres.

    Returns:
        Lista de strings — cada string é um chunk do documento.
    """
    if len(text) <= chunk_size:
        return [text]

    # Modo semântico: respeita hierarquia de cabeçalhos Markdown
    if _has_markdown_structure(text):
        return _split_by_headers(text, chunk_size, overlap)

    # Modo size-based (fallback): dividir por parágrafos duplos
    paragraphs = re.split(r"\n\n+", text)

    chunks: List[str] = []
    current: List[str] = []
    current_len = 0

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        para_len = len(para)

        # Parágrafo maior que chunk_size: subdividir por sentenças
        if para_len > chunk_size:
            # Fechar chunk atual se houver conteúdo
            if current:
                chunks.append("\n\n".join(current))
                current = []
                current_len = 0
            # Subdividir por sentença
            sub_chunks = _split_by_sentences(para, chunk_size)
            chunks.extend(sub_chunks)
            continue

        # Adicionar parágrafo ao chunk atual ou iniciar novo
        if current_len + para_len + 2 > chunk_size and current:
            chunks.append("\n\n".join(current))
            # Carregar overlap: últimos parágrafos que cabem no overlap
            current, current_len = _build_overlap_prefix(current, overlap)

        current.append(para)
        current_len += para_len + 2  # +2 para "\n\n"

    if current:
        chunks.append("\n\n".join(current))

    return chunks if chunks else [text]


def _split_by_sentences(text: str, chunk_size: int) -> List[str]:
    """Subdivide um parágrafo longo em chunks por sentenças."""
    # Separador de sentenças: ., !, ? seguidos de espaço ou fim
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: List[str] = []
    current_parts: List[str] = []
    current_len = 0

    for sent in sentences:
        sent_len = len(sent)
        if current_len + sent_len + 1 > chunk_size and current_parts:
            chunks.append(" ".join(current_parts))
            current_parts = []
            current_len = 0
        current_parts.append(sent)
        current_len += sent_len + 1

    if current_parts:
        chunks.append(" ".join(current_parts))

    return chunks if chunks else [text]


def _build_overlap_prefix(
    current: List[str], overlap: int
) -> Tuple[List[str], int]:
    """Seleciona parágrafos do final do chunk atual para o overlap do próximo."""
    overlap_parts: List[str] = []
    overlap_len = 0

    for para in reversed(current):
        para_len = len(para)
        if overlap_len + para_len + 2 > overlap:
            break
        overlap_parts.insert(0, para)
        overlap_len += para_len + 2

    return overlap_parts, overlap_len


def _has_markdown_structure(text: str, min_headers: int = 2) -> bool:
    """True se o texto tem ≥ min_headers cabeçalhos ATX Markdown.

    Limiar de 2 evita tratar documento com título único (sem subdivisão real)
    como estruturado — esse caso é servido melhor pelo split por parágrafo.
    """
    return len(_ATX_HEADER.findall(text)) >= min_headers


def _parse_markdown_sections(text: str) -> List[Tuple[str, str]]:
    """Divide texto em (header_line, section_text) por cabeçalho ATX.

    O preâmbulo antes do primeiro cabeçalho vira seção com header_line vazia.
    Cada section_text inclui o próprio cabeçalho como primeira linha para
    preservar contexto quando a seção é usada como chunk isolado.

    Returns:
        Lista de (header_line, section_text).
    """
    sections: List[Tuple[str, str]] = []
    # Encontrar todas as posições de cabeçalhos ATX
    matches = list(_ATX_HEADER.finditer(text))

    # Preâmbulo antes do primeiro cabeçalho
    if matches and matches[0].start() > 0:
        preamble = text[: matches[0].start()].strip()
        if preamble:
            sections.append(("", preamble))
    elif not matches:
        # Sem cabeçalhos: texto inteiro como seção única com header vazio
        sections.append(("", text.strip()))
        return sections

    for i, m in enumerate(matches):
        header_line = m.group(0).rstrip()
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        section_body = text[start:end].strip()
        sections.append((header_line, section_body))

    return sections


def _split_by_headers(text: str, chunk_size: int, overlap: int) -> List[str]:
    """Agrupa seções Markdown em chunks respeitando chunk_size como teto.

    - Seções pequenas consecutivas → empacotadas no mesmo chunk.
    - Seção isolada > chunk_size → corpo subdividido via _split_by_sentences;
      cada subchunk recebe o cabeçalho da seção como prefixo de contexto.
    - Overlap entre chunks consecutivos via _build_overlap_prefix (em parágrafos).
    """
    sections = _parse_markdown_sections(text)
    chunks: List[str] = []
    current_parts: List[str] = []  # partes do chunk em construção (parágrafos)
    current_len = 0

    def _flush(parts: List[str]) -> Tuple[List[str], int]:
        """Emite um chunk e retorna o prefixo de overlap para o próximo."""
        chunks.append("\n\n".join(parts))
        return _build_overlap_prefix(parts, overlap)

    for _header_line, section_text in sections:
        section_len = len(section_text)

        if section_len > chunk_size:
            # Seção gigante: fechar chunk atual, depois subdividir o corpo
            if current_parts:
                current_parts, current_len = _flush(current_parts)

            # Separar cabeçalho do corpo para subdivisão
            lines = section_text.split("\n", 1)
            header_prefix = lines[0].strip() if len(lines) > 1 else ""
            body = lines[1].strip() if len(lines) > 1 else section_text

            sub_chunks = _split_by_sentences(body, chunk_size)
            for sub in sub_chunks:
                if header_prefix:
                    chunk_text = header_prefix + "\n\n" + sub
                else:
                    chunk_text = sub
                chunks.append(chunk_text)
            # Após seção gigante não há overlap estrutural — próximo chunk começa limpo
            current_parts = []
            current_len = 0
            continue

        # Seção cabe: tentar adicionar ao chunk atual
        if current_len + section_len + 2 > chunk_size and current_parts:
            current_parts, current_len = _flush(current_parts)

        current_parts.append(section_text)
        current_len += section_len + 2

    if current_parts:
        chunks.append("\n\n".join(current_parts))

    return chunks if chunks else [text]


# ---------------------------------------------------------------------------
# Geração do bloco SOURCE
# ---------------------------------------------------------------------------


# Tamanho do início do documento usado quando o .bib não tem abstract.
SOURCE_EXCERPT_CHARS = 500


def _clean_bib_value(value: str) -> str:
    """Valor de campo BibTeX → texto corrido (sem chaves de proteção nem quebras)."""
    return re.sub(r"\s+", " ", value.replace("{", "").replace("}", "")).strip()


def _build_source_context(
    ctx: dict, bibref: str, document_excerpt: str
) -> Tuple[str, str]:
    """Texto que o LLM lê para preencher o SOURCE, e de onde ele veio.

    O abstract descreve objetivo, método, dados e resultados; o início do
    documento costuma ser só título e introdução. Por isso, se a entrada do
    .bib tem abstract, o contexto é título + palavras-chave + abstract inteiro.
    Sem abstract, cai para os primeiros SOURCE_EXCERPT_CHARS do documento.

    Returns:
        (contexto, origem) — origem é "abstract from the .bib" ou "início do documento".
    """
    entry = (ctx.get("bib_entries") or {}).get(bibref.lstrip("@").strip().lower()) or {}
    abstract = _clean_bib_value(entry.get("abstract", ""))
    if abstract:
        parts = []
        title = _clean_bib_value(entry.get("title", ""))
        if title:
            parts.append(f"Title: {title}")
        keywords = _clean_bib_value(entry.get("keywords", ""))
        if keywords:
            parts.append(f"Keywords: {keywords}")
        parts.append(f"Abstract: {abstract}")
        return "\n".join(parts), "abstract from the .bib"
    return document_excerpt[:SOURCE_EXCERPT_CHARS].strip(), "start of the document"


async def _generate_source_block(
    ctx: dict,
    bibref: str,
    document_excerpt: str,
    llm_client: LLMClient,
) -> str:
    """Gera um bloco SOURCE para o documento.

    O contexto enviado ao LLM é o abstract do .bib quando existe, senão o início
    do documento (ver _build_source_context).

    Caminho preferencial: JSON + assembler (build_source_schema → call_json_async
    → assemble_source). A moldura determinística do assembler emite indentação
    canônica, separadores e `NA` por construção — eliminando os erros de extração
    por regex, indentação inconsistente e campo REQUIRED ausente. Cai para o
    caminho de texto livre (extração por regex tolerante) se o JSON falhar.

    Args:
        ctx: Contexto do projeto.
        bibref: Referência bibliográfica.
        document_excerpt: Primeiro chunk do documento (usado sem abstract no .bib).
        llm_client: Cliente LLM.

    Returns:
        String com o bloco SOURCE...END SOURCE.
    """
    excerpt, origin = _build_source_context(ctx, bibref, document_excerpt)
    logger.info("SOURCE @%s: contexto = %s (%d chars)", bibref, origin, len(excerpt))

    # Caminho JSON + assembler (preferencial)
    try:
        schema = build_source_schema(ctx)
        messages = build_document_source_values_prompt(ctx, bibref, excerpt)
        data = await llm_client.call_json_async(
            messages, schema, temperature=0.0, context=("source",)
        )
        if data is not None:
            return assemble_source(ctx, bibref, data)
    except Exception as exc:
        logger.debug("SOURCE JSON path failed (%s) — using free text", exc)

    # Instrução especializada para gerar apenas SOURCE
    source_messages = [
        {
            "role": "system",
            "content": (
                _source_text(ctx, "system") + _build_source_fields_instruction(ctx)
            ),
            "cache": True,
        },
        {
            "role": "user",
            "content": (
                f"BIBREF: @{bibref}\n"
                f"<excerpt>{excerpt}</excerpt>\n\n"
                + _source_text(ctx, "user")
            ),
            "cache": False,
        },
    ]

    # O contexto é passado como parâmetro (não via set_context na thread atual):
    # call_async roda em thread worker, onde o threading.local desta thread não
    # é visível. Sem isto o evento SOURCE recebe phase="chunk" e some da Etapa 1.
    raw = await llm_client.call_async(
        source_messages, temperature=0.0, context=("source",)
    )
    raw = _strip_markdown_fences(raw)

    # Extrair o bloco SOURCE da resposta. Tolerante a:
    #  - indentação à esquerda de SOURCE/END SOURCE (LLM aninha em explicação)
    #  - whitespace variável entre END e SOURCE; caixa diferente
    #  - texto explicativo antes/depois do bloco
    source_match = re.search(
        r"^[ \t]*SOURCE[ \t]+@\S+.*?^[ \t]*END[ \t]+SOURCE",
        raw,
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    if source_match:
        extracted = _dedent_block(source_match.group(0))
        return _patch_required_source_fields(extracted, ctx)

    # Fallback: tentar construir um SOURCE mínimo
    logger.warning(
        "Could not extract a SOURCE block from the response for %s — "
        "using a minimal SOURCE. Response (first 200 chars): %r",
        bibref, raw[:200],
    )
    return _patch_required_source_fields(f"SOURCE @{bibref}\nEND SOURCE", ctx)


def _dedent_block(block: str) -> str:
    """Remove indentação comum à esquerda do bloco inteiro, preservando a
    indentação relativa dos campos.

    Necessário quando o LLM aninha o bloco SOURCE inteiro sob uma explicação,
    deixando todas as linhas com um prefixo de espaços que quebraria o parser.
    """
    lines = block.splitlines()
    if not lines:
        return block.strip()
    # Indentação da linha de abertura (SOURCE @...) define o offset a remover
    opening_indent = len(lines[0]) - len(lines[0].lstrip(" \t"))
    if opening_indent == 0:
        return block.strip()
    dedented = []
    for line in lines:
        # Remove até `opening_indent` chars de whitespace do início
        stripped = line
        for _ in range(opening_indent):
            if stripped[:1] in (" ", "\t"):
                stripped = stripped[1:]
            else:
                break
        dedented.append(stripped)
    return "\n".join(dedented).strip()


def _patch_required_source_fields(source_block: str, ctx: dict) -> str:
    """Insere `campo: NA` para campos REQUIRED ausentes no bloco SOURCE.

    Garante conformidade estrutural mesmo quando o LLM omite um campo obrigatório,
    espelhando o comportamento do block_assembler para blocos ITEM.
    """
    required = ctx.get("required_source", [])
    if not required:
        return source_block

    # Encontrar linha END SOURCE para inserir antes dela
    end_match = re.search(r"^END SOURCE", source_block, re.MULTILINE)
    if not end_match:
        return source_block

    missing = [
        name for name in required
        if not re.search(rf"^[ \t]+{re.escape(name)}\s*:", source_block, re.MULTILINE)
    ]
    if not missing:
        return source_block

    # Detectar a indentação dos campos já presentes no bloco. A gramática usa um
    # Indenter (estilo Python): linhas de campo precisam ter EXATAMENTE a mesma
    # indentação, senão um _INDENT extra aninha o campo e ele some do SOURCE.
    indent = _detect_block_indent(source_block)

    insert_pos = end_match.start()
    patch_lines = "".join(f"{indent}{name}: NA\n" for name in missing)
    return source_block[:insert_pos] + patch_lines + source_block[insert_pos:]


def _detect_block_indent(block: str) -> str:
    """Retorna a indentação (espaços/tabs) do primeiro campo do bloco.

    Inspeciona a primeira linha indentada após a linha de abertura. Default
    de 4 espaços caso o bloco não tenha nenhum campo (ex: SOURCE vazio).
    """
    for line in block.splitlines()[1:]:  # pula a linha de abertura (SOURCE @...)
        m = re.match(r"^([ \t]+)\S", line)
        if m:
            return m.group(1)
    return "    "


# Prompt do SOURCE em texto livre: segue o idioma do projeto
# (SYNESIS_CODER_LANGUAGE, lido em ctx["output_language"]). Português quando o
# projeto declara pt; inglês nos demais casos, inclusive sem declaração.
_SOURCE_TEXTS = {
    "pt": {
        "system": (
            "Você é um codificador de pesquisa qualitativa.\n"
            "Gere APENAS um bloco SOURCE Synesis para o documento abaixo.\n"
            "NÃO gere blocos ITEM, ONTOLOGY ou qualquer outro tipo.\n"
            "NÃO use markdown ou formatação extra.\n\n"
        ),
        "user": "Gere o bloco SOURCE para este documento.",
        "fields": "CAMPOS DO SOURCE:",
        "no_fields": "CAMPOS DO SOURCE: nenhum campo definido no template.",
        "format": "\nFORMATO:\n  SOURCE @{bibref}\n    {campo}: {valor}\n  END SOURCE",
    },
    "en": {
        "system": (
            "You are a qualitative research coder.\n"
            "Generate ONLY one Synesis SOURCE block for the document below.\n"
            "Do NOT generate ITEM, ONTOLOGY or any other block type.\n"
            "Do NOT use markdown or extra formatting.\n\n"
        ),
        "user": "Generate the SOURCE block for this document.",
        "fields": "SOURCE FIELDS:",
        "no_fields": "SOURCE FIELDS: no field defined in the template.",
        "format": "\nFORMAT:\n  SOURCE @{bibref}\n    {field}: {value}\n  END SOURCE",
    },
}


def _source_language(ctx: dict) -> str:
    language = str(ctx.get("output_language") or "").strip().lower()
    return "pt" if language.startswith("pt") else "en"


def _source_text(ctx: dict, key: str) -> str:
    return _SOURCE_TEXTS[_source_language(ctx)][key]


def _build_source_fields_instruction(ctx: dict) -> str:
    """Instrução sobre os campos SOURCE disponíveis no template."""
    source_fields = ctx.get("source_fields", {})
    required_source = ctx.get("required_source", [])

    if not source_fields:
        return _source_text(ctx, "no_fields")

    lines = [_source_text(ctx, "fields")]
    for name, spec in source_fields.items():
        req = "REQUIRED" if name in required_source else "OPTIONAL"
        # DESCRIPTION e GUIDELINES juntas, como nos demais prompts.
        instruction = describe_field(spec).replace("\n", "\n    ")
        lines.append(f"  {name} ({spec.type.name}) [{req}]: {instruction}")

    lines.append(_source_text(ctx, "format"))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Deduplicação de ITEMs
# ---------------------------------------------------------------------------


def _normalize_concept(s: str) -> str:
    """Normaliza nome de conceito para comparação (lowercase, strip)."""
    return s.strip().lower().replace(" ", "_")


def _extract_chain_tuples(
    item_text: str, chain_fields: Optional[dict] = None
) -> List[Tuple[str, str, str]]:
    """Extrai a primeira tupla (A, RELACAO, B) de cada cadeia do ITEM, para deduplicação.

    Args:
        chain_fields: {nome do campo CHAIN (minúsculo): qualificado?}, pelo TIPO
            no template. Antes, qualquer campo cujo valor tivesse `->` era lido
            como cadeia, e toda cadeia como qualificada — numa cadeia simples
            (`A -> B -> C`), `B` virava relação. None mantém esse comportamento
            antigo (sem template conhecido).
    """
    tuples: List[Tuple[str, str, str]] = []
    for line in item_text.splitlines():
        line = line.strip()
        m = re.match(r"([a-zA-Z_][\w]*)\s*:\s*(.+)", line)
        if not m:
            continue
        qualified = True
        if chain_fields is not None:
            if m.group(1).lower() not in chain_fields:
                continue
            qualified = chain_fields[m.group(1).lower()]
        parts = [p.strip() for p in re.split(r"\s*->\s*", m.group(2))]
        if qualified and len(parts) >= 3:
            tuples.append((_normalize_concept(parts[0]), parts[1].strip().upper(),
                           _normalize_concept(parts[2])))
        elif not qualified and len(parts) >= 2:
            tuples.append((_normalize_concept(parts[0]), "", _normalize_concept(parts[1])))
    return tuples


def _chain_fields_of(ctx: dict) -> dict:
    """{campo CHAIN do ITEM (minúsculo): declara RELATIONS?}, pelo TIPO."""
    return {
        name.lower(): bool(getattr(spec, "relations", None))
        for name, spec in (ctx.get("item_fields") or {}).items()
        if getattr(getattr(spec, "type", None), "name", "") == "CHAIN"
    }


def _item_signature(
    item_text: str, quotation_field: Optional[str] = None,
    chain_fields: Optional[dict] = None,
) -> frozenset:
    """Gera uma assinatura para um bloco ITEM para deduplicação.

    A assinatura inclui:
    - Normalização do campo quotation (nome derivado do template, nunca hardcoded)
      — primeiros 100 chars do valor
    - Todas as tuplas (A, REL, B) de chains

    Retorna um frozenset de strings que representa o conteúdo do item.
    Retorna frozenset vazio se nenhum dos campos identificadores for encontrado
    (item será sempre preservado pelo merge_and_dedup).
    """
    sig = set()

    if quotation_field:
        # Busca dinâmica pelo nome real do campo no template
        q_match = re.search(
            rf"^\s*{re.escape(quotation_field)}\s*:\s*(.+?)(?=\n\s*\w|\Z)",
            item_text,
            re.MULTILINE | re.DOTALL,
        )
        if q_match:
            raw_text = q_match.group(1).strip()
            norm = re.sub(r"['\"\s]+", " ", raw_text.lower()).strip()[:100]
            sig.add(f"quotation:{norm}")

    # Extrair chains
    for a, rel, b in _extract_chain_tuples(item_text, chain_fields):
        sig.add(f"chain:{a}:{rel}:{b}")

    return frozenset(sig)


def merge_and_dedup(
    item_blocks: List[str], quotation_field: Optional[str] = None,
    chain_fields: Optional[dict] = None,
) -> str:
    """Combina e deduplica blocos ITEM de múltiplos chunks.

    Deduplicação por igualdade exata de assinatura normalizada:
    - Mesmo campo quotation (primeiros 100 chars) → duplicata
    - Mesmas tuplas (A, REL, B) de chains → duplicata

    Deduplicação é por igualdade exata (frozenset), nunca por proximidade,
    para evitar remoção de ITEMs distintos que compartilham alguns campos.
    Em caso de dúvida (assinatura vazia), preservar.

    Args:
        item_blocks: Lista de strings, cada uma sendo um bloco ITEM.
        quotation_field: Nome do campo QUOTATION no template (ex: "trecho").
            None desativa a parte da assinatura baseada em quotation.

    Returns:
        String com todos os blocos ITEM únicos concatenados.
    """
    seen_sigs: set = set()
    unique_items: List[str] = []

    for item in item_blocks:
        item = item.strip()
        if not item:
            continue

        sig = _item_signature(item, quotation_field=quotation_field, chain_fields=chain_fields)

        # Item sem assinatura identificável → sempre preservar
        if not sig:
            unique_items.append(item)
            continue

        if sig not in seen_sigs:
            unique_items.append(item)
            seen_sigs.add(sig)

    return "\n\n".join(unique_items)


# ---------------------------------------------------------------------------
# Processamento assíncrono de um chunk
# ---------------------------------------------------------------------------


async def _generate_chunk_syn(
    ctx: dict,
    bibref: str,
    chunk: str,
    chunk_index: int,
    total_chunks: int,
    llm_client: LLMClient,
    context: tuple,
) -> str:
    """Gera o texto Synesis de um chunk, preferindo o caminho JSON (Opção 3).

    Caminho JSON: prompt de valores → call_json_async(schema) → assembler. Cai
    para texto livre quando o backend não suporta json_schema ou a resposta não
    é JSON válido (call_json_async retorna None).
    """
    if llm_client.supports_json_schema():
        schema = build_item_schema(ctx, allow_absence=True)
        messages = build_document_values_prompt(
            ctx, bibref, chunk, chunk_index, total_chunks
        )
        data = await llm_client.call_json_async(
            messages, schema, temperature=0.0, context=context
        )
        if data is not None:
            return assemble_items(ctx, bibref, data) or absence_line(data)

    messages = build_document_prompt(ctx, bibref, chunk, chunk_index, total_chunks)
    return await llm_client.call_async(messages, temperature=0.0, context=context)


async def _process_chunk(
    bibref: str,
    chunk: str,
    chunk_index: int,
    total_chunks: int,
    ctx: dict,
    llm_client: LLMClient,
    semaphore: asyncio.Semaphore,
) -> Tuple[int, List[str], bool]:
    """Processa um chunk e retorna os blocos ITEM extraídos.

    Args:
        bibref: Referência bibliográfica.
        chunk: Texto do chunk.
        chunk_index: Índice do chunk (0-based).
        total_chunks: Total de chunks.
        ctx: Contexto do projeto.
        llm_client: Cliente LLM compartilhado.
        semaphore: Semáforo de concorrência.

    Returns:
        (chunk_index, item_blocks, success)
    """
    async with semaphore:
        logger.debug(
            "Processing chunk %d/%d of @%s", chunk_index + 1, total_chunks, bibref
        )
        context = ("chunk", chunk_index, total_chunks)

        try:
            raw = await _generate_chunk_syn(
                ctx, bibref, chunk, chunk_index, total_chunks, llm_client, context
            )
        except Exception as exc:
            logger.error(
                "LLM call failed for chunk %d of @%s: %s",
                chunk_index + 1, bibref, exc,
            )
            return chunk_index, [], False

        # Validar e corrigir — a correção usa o caminho JSON quando disponível
        annotation_key = f"{bibref}_chunk{chunk_index}.syn"
        json_fix = None
        if llm_client.supports_json_schema():
            json_fix = make_json_fix_async(
                llm_client,
                build_document_values_prompt(ctx, bibref, chunk, chunk_index, total_chunks),
                build_item_schema(ctx, allow_absence=True),
                lambda data: assemble_items(ctx, bibref, data),
                context,
            )
        # O trecho tambem e conferido com a fonte dentro do laco (K5): o pedaco e o
        # texto que o modelo leu.
        quotation_check = build_quotation_check(ctx, bibref, chunk)
        final_syn, success = await validate_and_fix_async(
            raw, ctx, llm_client, annotation_key=annotation_key,
            recorder=llm_client.recorder, context=context, scope="item",
            json_fix=json_fix,
            generation_messages=build_document_prompt(
                ctx, bibref, chunk, chunk_index, total_chunks
            ),
            quotation_check=quotation_check,
        )

        # Extrair apenas blocos ITEM
        extracted = _extract_item_blocks(final_syn)
        if not extracted:
            # Tentar extrair do raw se validate falhou mas há ITEMs
            extracted = _extract_item_blocks(_strip_markdown_fences(raw))

        item_blocks = [
            b.strip()
            for b in re.split(r"\n\n(?=ITEM\s+@)", extracted)
            if b.strip().startswith("ITEM")
        ]

        # Esgotadas as correções, um ITEM inválido derrubava o pedaço inteiro e os
        # ITEMs corretos iam junto para o .rejected (K4). Cada ITEM é validado
        # sozinho: os válidos entram, só os inválidos ficam de fora.
        dropped: List[str] = []
        if not success and item_blocks:
            kept, left_out = split_valid_items(
                item_blocks, ctx, annotation_key, quotation_check
            )
            if kept:
                logger.warning(
                    "Chunk %d/%d of @%s: %d of %d ITEMs accepted; %d left out (see .rejected)",
                    chunk_index + 1, total_chunks, bibref,
                    len(kept), len(item_blocks), len(left_out),
                )
                item_blocks, dropped, success = kept, left_out, True

        # Conceito novo que é sinônimo de um conceito do vocabulário volta ao preferido
        # (K6); cada troca fica no log.
        swaps: list = []
        if success and item_blocks and ctx.get("synonym_map") is not None:
            swapped: List[str] = []
            for block in item_blocks:
                new_block, block_swaps = swap_in_text(block, ctx)
                swapped.append(new_block)
                swaps.extend(block_swaps)
            item_blocks = swapped

        # Pedaço sem ITEM: ausência declarada é uma conclusão; vazio sem motivo é
        # inconclusivo e conta como falha (antes, contava como pedaço válido).
        if not item_blocks and success:
            reason = absence_reason(raw)
            if reason:
                logger.debug(
                    "Chunk %d/%d of @%s: nothing to annotate (%s)",
                    chunk_index + 1, total_chunks, bibref, reason,
                )
            else:
                success = False
                logger.warning(
                    "Chunk %d/%d of @%s: no ITEM and no reason — inconclusive",
                    chunk_index + 1, total_chunks, bibref,
                )

        if llm_client.recorder is not None:
            # Nº de correções = chamadas fix registradas para este chunk.
            corrections = sum(
                1
                for c in llm_client.recorder._llm_calls
                if c.phase == "fix" and c.context and c.context[1] == chunk_index
            )
            llm_client.recorder.record_chunk_summary(
                context=context,
                items_generated=len(item_blocks),
                corrections=corrections,
                success=success,
            )

        logger.debug(
            "Chunk %d/%d: %d ITEMs extracted (ok=%s)",
            chunk_index + 1, total_chunks, len(item_blocks), success,
        )
        return chunk_index, ChunkBlocks(item_blocks, dropped, swaps), success


# ---------------------------------------------------------------------------
# Ponto de entrada público
# ---------------------------------------------------------------------------


def process_document(
    project_path: Path,
    bibref: str,
    input_path: Path,
    output_path: Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    concurrent: int = 3,
    model: str | None = None,
    format: str = "plain",
    debug: bool = False,
    overwrite: bool = False,
    backup: bool = False,
    prompt_only: bool = False,
    *,
    client: Optional[object] = None,
    phase: Optional[str] = None,
) -> str:
    """Processa um documento longo, gerando anotações Synesis (.syn).

    Args:
        project_path: Caminho para o arquivo .synp.
        bibref: Referência bibliográfica (chave BibTeX).
        input_path: Caminho para o arquivo .txt ou .md.
        output_path: Caminho de saída para o arquivo .syn.
        chunk_size: Tamanho máximo de cada chunk em caracteres.
        overlap: Tamanho do overlap entre chunks em caracteres.
        concurrent: Número máximo de chamadas LLM simultâneas.
        model: ID do modelo LLM (sobrescreve env SYNESIS_CODER_MODEL).
        format: "plain" (resumo simples) ou "verbose" (com header).
        debug: Se True, gera um relatório Markdown de auditoria do pipeline LLM
            ao lado do arquivo de saída (<projeto>_<bibref>_debug.md).
        overwrite: Se True, sobrescreve output existente sem confirmação.
        backup: Se True, cria backup (.syn.bak) do output existente antes de gravar.
        client: Cliente de modelo a usar no lugar de `LLMClient(...)`, com a mesma
            interface (teste, registro de chamadas, handoff). None = padrão.
        phase: Nome de uma `PHASE ANNOTATIONS` de extração (sem INPUT): gera só os
            campos dessa fase e valida até ela (SEP-0003). None = todos os campos.
        prompt_only: Se True, retorna o prompt montado em Markdown e não chama
            o LLM (nenhum arquivo é escrito).

    Returns:
        String com resumo da execução, ou o prompt em Markdown quando
        prompt_only=True.
    """
    if prompt_only:
        from synesis_coder.prompt_dump import dump_prompt

        # O prompt de chunk é o dominante do modo (o SOURCE é gerado uma vez).
        # Usa o chunk 0 real — passa pela mesma limpeza e divisão da execução.
        text = clean_document(read_document(input_path))
        chunks = split_into_chunks(text, chunk_size=chunk_size, overlap=overlap)
        ctx = load_project(
            project_path, load_annotations=True, tolerate_annotation_errors=True,
            until_phase=phase,
        )
        if phase:
            from synesis_coder.annotation_phase import extraction_context

            ctx = extraction_context(project_path, phase, ctx)
        return dump_prompt(
            ctx, mode="document", bibref=bibref,
            text=chunks[0] if chunks else "",
        )

    return asyncio.run(
        _process_document_async(
            project_path, bibref, input_path, output_path,
            chunk_size, overlap, concurrent, model, format, debug,
            overwrite, backup, client=client, phase=phase,
        )
    )



def _rejected_text(bibref: str, total_chunks: int, rejected: dict) -> str:
    """Conteúdo do arquivo .rejected: os ITEMs dos trechos que falharam, por trecho."""
    lines = [
        f"# synesis-coder document: chunks of @{bibref} that failed validation.",
        "# These ITEMs are NOT in the project. Review them and copy into the .syn",
        "# only what is right; this file is not read by the compiler.",
    ]
    for idx in sorted(rejected):
        lines.append("")
        lines.append(f"# --- chunk {idx + 1} of {total_chunks} ---")
        lines.extend(rejected[idx])
    return "\n".join(lines) + "\n"


async def _process_chunks_versioned(
    bibref: str,
    chunks: List[str],
    ctx: dict,
    llm_client: LLMClient,
    concurrent: int,
    progress: BatchProgress,
    rejected: Optional[dict] = None,
    report: Optional[Any] = None,
) -> Tuple[dict, int, int]:
    """Processa os trechos em LOTES que compartilham uma versão da lista de conceitos.

    Antes, todos os trechos usavam a lista carregada no início e não viam os
    conceitos uns dos outros. Regra: todo trecho de um lote usa a MESMA versão;
    só trechos concluídos e VÁLIDOS (após validate_and_fix) entram na versão
    seguinte — o contexto não depende da ordem em que as chamadas terminam.
    `SYNESIS_CODER_CONCEPT_REFRESH=0` restaura o comportamento antigo (lote único).

    Returns:
        (resultados por índice de trecho, total ok, total com falha). Os resultados
        trazem só os trechos VÁLIDOS. Os blocos de um trecho que falhou vão para
        `rejected` (índice -> blocos), quando o dict é passado, e nunca para o .syn.
    """
    total_chunks = len(chunks)
    semaphore = asyncio.Semaphore(concurrent)
    refresh = refresh_every(concurrent)
    lote = refresh if refresh > 0 else max(1, total_chunks)
    use_concepts = refresh > 0 and has_open_term_fields(ctx.get("item_fields", {}))
    ctx_lote = ctx

    results_by_index: dict = {}
    total_ok = 0
    total_fail = 0
    versoes = 0
    for inicio in range(0, total_chunks, lote):
        indices = range(inicio, min(total_chunks, inicio + lote))
        tasks = [
            _process_chunk(
                bibref, chunks[i], i, total_chunks, ctx_lote, llm_client, semaphore
            )
            for i in indices
        ]
        validos: List[str] = []
        for coro in asyncio.as_completed(tasks):
            idx, item_blocks, success = await coro
            if report is not None:
                # Progresso (ponto 5): o pedaço entra no relatório assim que termina; a
                # linha final, depois da consolidação, registra o arquivo.
                report.record(f"{bibref}#chunk{idx + 1}", execution="completed" if success else "failed",
                              structure="accepted" if success else "rejected", items=len(item_blocks),
                              note="done; output written when the document ends")
            if success:
                results_by_index[idx] = item_blocks
                total_ok += 1
                validos.extend(item_blocks)
                left_out = getattr(item_blocks, "dropped", None)
                if left_out and rejected is not None:
                    rejected.setdefault(idx, []).extend(left_out)
            else:
                total_fail += 1
                if rejected is not None and item_blocks:
                    rejected[idx] = item_blocks
            progress.mark(success=success)
        if use_concepts and validos and inicio + lote < total_chunks:
            novos = concepts_from_item_blocks(validos, ctx.get("item_fields", {}))
            if novos:
                ctx_lote = {**ctx_lote, "code_index": with_concepts(ctx_lote["code_index"], novos)}
                versoes += 1
    if versoes:
        logger.info(
            "Concept list updated %d time(s) during the document (batches of %d chunks).",
            versoes, lote,
        )
    return results_by_index, total_ok, total_fail

async def _process_document_async(
    project_path: Path,
    bibref: str,
    input_path: Path,
    output_path: Path,
    chunk_size: int,
    overlap: int,
    concurrent: int,
    model: str | None,
    format: str,
    debug: bool = False,
    overwrite: bool = False,
    backup: bool = False,
    client: Optional[object] = None,
    phase: Optional[str] = None,
) -> str:
    """Implementação assíncrona do processamento de documento."""

    start_time = time.monotonic()

    # 1. Carregar documento e filtrar ruído antes do chunking
    text = read_document(input_path)
    original_len = len(text)
    text = clean_document(text)
    cleaned_len = len(text)
    reduction_pct = 100 * (original_len - cleaned_len) / original_len if original_len else 0

    # 2. Dividir em chunks
    chunks = split_into_chunks(text, chunk_size=chunk_size, overlap=overlap)
    total_chunks = len(chunks)
    logger.info(
        "Input: %s (%s chars, %d chunks, −%.0f%% after cleaning)",
        input_path.name, _human_chars(cleaned_len), total_chunks, reduction_pct,
    )

    # 3. Carregar contexto do projeto — anotações pré-existentes inválidas são toleradas
    # porque este modo irá substituí-las; erros de template/bibref ainda abortam.
    ctx = load_project(
        project_path, load_annotations=True, tolerate_annotation_errors=True, until_phase=phase,
    )
    if phase:
        # Extração em fases (SEP-0003): só os campos desta fase, validados até ela.
        from synesis_coder.annotation_phase import extraction_context

        ctx = extraction_context(project_path, phase, ctx)

    # 3b. Pré-validar bibref (abort precoce — elimina E001 antes de gastar LLM)
    assert_bibref_known(ctx, bibref)
    # Codebook interno: a anotação anterior deste documento não serve de exemplo a si mesma
    codebook.exclude(ctx, [bibref])

    # 4. Inicializar LLM client (com recorder de debug se solicitado)
    recorder = DebugRecorder() if debug else None
    if client is not None:
        llm_client = client
    else:
        # Com --phase, o modelo e a conexão são os da fase (SYNESIS_CODER_PHASE_<NOME>_*).
        from synesis_coder.annotation_phase import phase_client_kwargs

        llm_client = LLMClient(**phase_client_kwargs(project_path, phase, model), recorder=recorder)
    runtime_banner(llm_client, format=format, concurrent=concurrent)
    report = RunReport.start(
        project_path, "document",
        [f"{bibref}#chunk{i + 1}" for i in range(total_chunks)],
        model=getattr(llm_client, "model", None),
    )

    if recorder is not None:
        recorder.record_session_header(
            project=project_path.stem,
            input_name=input_path.name,
            input_chars=cleaned_len,
            bibref=bibref,
            model=llm_client.model,
            backend=llm_client.backend,
            start=now_human(),
            total_chunks=total_chunks,
            chunk_size=chunk_size,
            overlap=overlap,
            temperature=0.0,
        )

    # 5. Gerar SOURCE block (primeiro trecho como contexto)
    logger.debug("Generating SOURCE block for @%s...", bibref)
    source_block = await _generate_source_block(
        ctx, bibref, chunks[0], llm_client
    )

    # 6. Processar chunks em paralelo (com semáforo), em LOTES que compartilham
    #    uma versão da lista de conceitos. Antes, todos os trechos usavam a lista
    #    carregada no início e não viam os conceitos uns dos outros. Regra: todo
    #    trecho de um lote usa a MESMA versão; só trechos concluídos e VÁLIDOS
    #    (após validate_and_fix) entram na versão seguinte — o contexto não
    #    depende da ordem em que as chamadas terminam.
    progress = BatchProgress(total_chunks, unit="chunk", usage=llm_client.usage)
    progress.start()
    rejected_by_index: dict = {}
    results_by_index, total_ok, total_fail = await _process_chunks_versioned(
        bibref, chunks, ctx, llm_client, concurrent, progress, rejected=rejected_by_index,
        report=report,
    )

    # 7. Combinar ITEMs em ordem de chunk. Só os trechos válidos: antes, os ITEMs de
    #    trechos que falharam na validação entravam no arquivo final.
    all_item_blocks: List[str] = []
    for i in range(total_chunks):
        all_item_blocks.extend(results_by_index.get(i, []))

    logger.debug(
        "Total ITEMs before deduplication: %d", len(all_item_blocks)
    )

    # 8. Deduplicar (nome do campo QUOTATION derivado do template)
    quotation_field = next(
        (
            name
            for name, spec in ctx.get("item_fields", {}).items()
            if spec.type.name == "QUOTATION"
        ),
        None,
    )
    combined_items = merge_and_dedup(
        all_item_blocks, quotation_field=quotation_field, chain_fields=_chain_fields_of(ctx)
    )
    final_item_blocks = [
        b.strip()
        for b in re.split(r"\n\n(?=ITEM\s+@)", combined_items)
        if b.strip().startswith("ITEM")
    ]
    logger.debug(
        "ITEMs after deduplication: %d", len(final_item_blocks)
    )

    # K7: trechos que se sobrepõem na mesma fonte são avisados, nunca removidos.
    overlap_note = summarize_overlaps(find_overlaps(
        combined_items,
        [name for name, spec in ctx.get("item_fields", {}).items() if spec.type.name == "QUOTATION"],
    ))
    if overlap_note:
        logger.warning("%s", overlap_note)

    # 9. Montar output final: SOURCE + ITEMs
    final_output = source_block + "\n\n" + combined_items

    # 10. Validação final
    has_errors = False
    try:
        validation = synesis.load(
            project_content=ctx["project_content"],
            template_content=ctx["template_content"],
            annotation_contents={output_path.name: final_output},
            **bibliography_kwargs(ctx),
            **until_kwargs(ctx),
        )
        has_errors = _has_structural_errors(validation)
        if has_errors:
            diag = validation.get_diagnostics(verbose=False)
            logger.warning("Final validation found structural errors:\n%s", diag)
    except Exception as exc:
        has_errors = True
        logger.warning("Final validation: parse error in the combined output: %s", exc)

    # 11. Gravar output (escrita atômica, com proteção de sobrescrita e backup)
    output_path = Path(output_path).resolve()
    safe_write_output(output_path, final_output + "\n", overwrite=overwrite, backup=backup)
    logger.debug("Escrito: %s", output_path)

    # 11b. Trechos que falharam: fora do .syn, num arquivo ao lado que o compilador não
    #      lê (não termina em .syn), como o .rejected do modo ontology.
    if rejected_by_index:
        rejected_path = output_path.with_suffix(output_path.suffix + ".rejected")
        rejected_path.write_text(
            _rejected_text(bibref, total_chunks, rejected_by_index), encoding="utf-8"
        )
        logger.warning(
            "%d chunk(s) failed validation; their ITEMs are NOT in the output. "
            "For review: %s", len(rejected_by_index), rejected_path,
        )

    elapsed = time.monotonic() - start_time
    items_count = len(final_item_blocks)
    status = "OK" if not has_errors else "WITH WARNINGS"

    # Degradação silenciosa: chunks que caíram para texto livre rodaram sem as
    # restrições do schema, mas o .syn resultante é sintaticamente válido.
    warn_schema_fallbacks(llm_client)

    # Gravar relatório de debug (--debug)
    if recorder is not None:
        recorder.record_session_footer(
            total_chunks=total_chunks,
            total_ok=total_ok,
            total_fail=total_fail,
            items_generated=len(all_item_blocks),
            items_dedup=items_count,
            tokens_line=llm_client.usage.summary_line(),
            elapsed=elapsed,
            validation="✅ OK" if not has_errors else "⚠️ WITH WARNINGS",
            output_file=output_path.name,
        )
        debug_path = output_path.parent / f"{project_path.stem}_{bibref}_debug.md"
        recorder.write(debug_path)
        logger.debug("Debug report written: %s", debug_path)

    logger.log(21,  # OK
        "Validation finished. %d unique items extracted (of %d total) in %.1fs.",
        items_count, len(all_item_blocks), elapsed,
    )
    logger.log(22, "%s", output_path)  # DEST

    # Relatório (A8): uma linha por pedaço. Pedaço válido sem ITEM só é possível com
    # ausência declarada (A2).
    rejected_path = output_path.with_suffix(output_path.suffix + ".rejected")
    for i in range(total_chunks):
        task = f"{bibref}#chunk{i + 1}"
        if i in results_by_index:
            n = len(results_by_index[i])
            left_out = len(rejected_by_index.get(i, ()))
            report.record(task, structure="accepted", output=output_path, items=n,
                          absence="declared by the model" if n == 0 else None,
                          note=f"{left_out} invalid ITEM(s) kept out of the .syn (see .rejected)"
                          if left_out else None)
        elif i in rejected_by_index:
            report.record(task, execution="failed", structure="rejected", output=rejected_path,
                          items=len(rejected_by_index[i]), note="ITEMs kept out of the .syn")
        else:
            report.record(task, execution="failed", structure="rejected",
                          note="no ITEM and no reason, or the model call failed")
    run_summary = report.finish()
    if report.enabled:
        logger.log(21, "%s — %s", summary_line(run_summary), report.run_dir)

    if format == "verbose":
        return (
            f"# synesis-coder document\n"
            f"# project: {project_path.stem}\n"
            f"# bibref: @{bibref}\n"
            f"# input: {input_path.name}\n"
            f"# chunks: {total_chunks} | ITEMs: {items_count} | validation: {status}\n"
            f"# {llm_client.usage.summary_line()}\n"
            f"# time: {elapsed:.1f}s\n"
        )

    return ""
