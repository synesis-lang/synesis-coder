"""Modo item: geração síncrona de um bloco ITEM Synesis a partir de um texto.

Fluxo:
    1. load_project() → ctx
    2. build_item_prompt(ctx, bibref, text) → messages
    3. LLMClient.call(messages) → raw_syn
    4. validate_and_fix(raw_syn, ctx, llm_client) → (syn, ok)
    5. Retorna syn (plain) ou syn + log de validação (verbose)
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from synesis_coder import codebook
from synesis_coder.block_assembler import (
    absence_line,
    absence_reason,
    assemble_items,
    count_item_blocks,
)
from synesis_coder.llm_client import LLMClient
from synesis_coder.project_loader import assert_bibref_known, load_project
from synesis_coder.prompt_builder import build_item_prompt, build_item_values_prompt
from synesis_coder.runtime_info import runtime_banner, warn_schema_fallbacks
from synesis_coder.schema_builder import build_item_schema
from synesis_coder.validator import make_json_fix, validate_and_fix


class NoAnnotation(Exception):
    """O modelo não devolveu nenhum ITEM (A2).

    `reason` traz o motivo declarado (ausência: concluído, nada a anotar) ou é None
    (vazio sem motivo: inconclusivo). A linha de comando decide a saída: a extensão do
    VS Code troca a seleção pelo stdout, então o motivo nunca vai para o stdout.
    """

    def __init__(self, reason: str | None):
        self.reason = reason
        super().__init__(reason or "the model returned no ITEM and gave no reason")


def process_item(
    project_path: Path,
    bibref: str,
    text: str,
    format: Literal["plain", "verbose"] = "plain",
    model: str | None = None,
    prompt_only: bool = False,
    *,
    client: object | None = None,
) -> str:
    """Gera um bloco ITEM Synesis a partir de um texto e bibref.

    Args:
        project_path: Caminho para o arquivo .synp.
        bibref: Referência bibliográfica (ex: "smith2024").
        text: Texto a ser codificado.
        client: Cliente de modelo a usar no lugar de `LLMClient(...)`, com a mesma
            interface (teste, registro de chamadas, handoff). None = padrão.
        format: "plain" retorna apenas o Synesis gerado;
                "verbose" inclui log de status e diagnósticos.
        model: ID do modelo LLM (sobrescreve env SYNESIS_CODER_MODEL).
        prompt_only: Se True, retorna o prompt montado em Markdown e não
            chama o LLM.

    Returns:
        String com o output Synesis (e log se format="verbose"), ou o prompt
        em Markdown quando prompt_only=True.
    """
    if prompt_only:
        from synesis_coder.prompt_dump import dump_prompt

        # Anotações desatualizadas em relação ao template não impedem a
        # inspeção do prompt — ver nota em abstract_mode.process_abstract.
        ctx = load_project(
            project_path, load_annotations=True, tolerate_annotation_errors=True
        )
        return dump_prompt(ctx, mode="item", bibref=bibref, text=text)

    # 1. Carregar contexto do projeto
    ctx = load_project(project_path, load_annotations=True)

    # 1b. Pré-validar bibref (abort precoce — elimina E001 antes de gastar LLM)
    assert_bibref_known(ctx, bibref)
    # Codebook interno: a anotação anterior desta referência não serve de exemplo a si mesma
    codebook.exclude(ctx, [bibref])

    client = client if client is not None else LLMClient(model=model)
    runtime_banner(client, format=format)

    # 2-3. Caminho JSON (Opção 3): LLM devolve valores → assembler monta o bloco.
    #      Fallback automático para texto livre quando o backend não suporta
    #      json_schema ou a resposta não é JSON válido.
    raw_syn = _generate_item_syn(ctx, bibref, text, client)
    declared_absence = absence_reason(raw_syn)

    # 4. Validar e corrigir (erros semânticos residuais: SCALE/BUNDLE/ARITY/código).
    #    A correção usa o caminho JSON (mesmo prompt e schema) quando disponível.
    json_fix = None
    if client.supports_json_schema():
        json_fix = make_json_fix(
            client,
            build_item_values_prompt(ctx, bibref, text),
            build_item_schema(ctx, allow_absence=True),
            lambda data: assemble_items(ctx, bibref, data),
        )
    final_syn, success = validate_and_fix(
        raw_syn, ctx, client, json_fix=json_fix,
        generation_messages=build_item_prompt(ctx, bibref, text),
    )

    # Nenhum ITEM: ausência declarada (concluído) ou vazio sem motivo (inconclusivo).
    # Antes, a saída vazia era devolvida como válida.
    if count_item_blocks(final_syn) == 0:
        raise NoAnnotation(declared_absence)

    # Degradação silenciosa: se o caminho JSON foi abandonado, este bloco saiu
    # sem as restrições do schema mesmo que a validação tenha passado.
    warn_schema_fallbacks(client)

    # 5. Formatar saída
    if format == "plain":
        return final_syn

    # verbose: inclui status
    status_line = "# OK" if success else "# WARNING: validation did not finish successfully"
    project_name = ctx["project_path"].stem
    header = (
        f"# synesis-coder item\n"
        f"# project: {project_name}\n"
        f"# bibref: @{bibref}\n"
        f"# {client.usage.summary_line()}\n"
        f"{status_line}\n"
    )
    return header + "\n" + final_syn


def _generate_item_syn(ctx: dict, bibref: str, text: str, client: LLMClient) -> str:
    """Gera o texto Synesis de ITEM(s), preferindo o caminho JSON (Opção 3).

    Tenta o caminho JSON: prompt de valores → call_json(schema) → assembler.
    Cai no caminho de texto livre quando o backend não suporta json_schema ou a
    resposta não é JSON válido (call_json retorna None).
    """
    if client.supports_json_schema():
        schema = build_item_schema(ctx, allow_absence=True)
        messages = build_item_values_prompt(ctx, bibref, text)
        data = client.call_json(messages, schema, temperature=0.0)
        if data is not None:
            return assemble_items(ctx, bibref, data) or absence_line(data)

    # Fallback: texto livre (comportamento pré-Opção 3)
    messages = build_item_prompt(ctx, bibref, text)
    return client.call(messages, temperature=0.0)
