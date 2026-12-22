"""Validação e correção de output Synesis via compilador.

O ciclo de correção usa temperature escalation para evitar loop
determinístico quando temperature=0:
    Tentativa 0: não aplicável (output já gerado)
    Tentativa 1 de correção: temperature=0.0
    Tentativa 2 de correção: temperature=0.2
    Tentativa 3 de correção: temperature=0.5
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Awaitable, Callable, List, Optional, Tuple

import synesis

from synesis_coder.project_loader import bibliography_kwargs
from synesis_coder.quotation_check import (
    QuotationCheck,
    quotation_diagnostics,
    quotation_problems,
)

if TYPE_CHECKING:
    from synesis_coder.debug_log import DebugRecorder
    from synesis_coder.llm_client import LLMClient

_log = logging.getLogger(__name__)

# Temperature escalation: cada elemento corresponde a uma tentativa de correção
CORRECTION_TEMPERATURES = [0.0, 0.2, 0.5]

_FIX_REJECTED_MSG = (
    "Correction rejected: the LLM returned FEWER blocks than it received "
    "(truncation). Keeping the previous version and moving on to the next "
    "attempt."
)


def until_kwargs(ctx: dict) -> dict:
    """`until_phase` para `synesis.load()` quando o contexto é de uma fase (SEP-0003).

    Só entra quando definido: um compilador anterior à opção não a conhece.
    """
    phase = ctx.get("until_phase")
    return {"until_phase": phase} if phase else {}


def _gen_kw(generation_messages: Optional[List[dict]]) -> dict:
    """Argumento opcional da correção em texto livre: só vai quando há mensagens.

    Clientes injetados antigos (que não conhecem o parâmetro) continuam funcionando
    quando o modo não passa as mensagens da geração.
    """
    return {"generation_messages": generation_messages} if generation_messages else {}


def _fix_system_prompt(ctx: dict, scope: str) -> str | None:
    """Reconstrói o system prompt da geração para reenviar na correção.

    Sem isso, a chamada de correção vai à API sem as GUIDELINES do template
    (réguas de score, proibições de domínio, code_index) — o modelo corrige
    enxergando apenas o diagnóstico estrutural do compilador, e o resultado
    degrada a cada iteração do laço.

    O texto é reconstruído a partir do mesmo `ctx` usado na geração, e
    `_build_*_system_prompt` é determinístico (sem timestamp/uuid/set), de modo
    que o prefixo casa byte-a-byte com o cache já gravado — o reenvio custa
    ~0.1x em vez de 1.0x.

    Args:
        ctx: Contexto do projeto (o mesmo passado à geração).
        scope: "item" para blocos ITEM isolados (modos item/document/refine);
            "abstract" para SOURCE + ITEMs (modos abstract/dataset);
            "ontology" para entradas ONTOLOGY (modo ontology).

    Returns:
        O system prompt, ou None se não for possível reconstruí-lo (nesse caso
        a correção mantém o comportamento antigo, sem contexto).
    """
    try:
        from synesis_coder.prompt_builder import (
            _build_abstract_system_prompt,
            _build_ontology_system_prompt,
            _build_system_prompt,
        )

        if scope == "abstract":
            return _build_abstract_system_prompt(ctx)
        if scope == "ontology":
            return _build_ontology_system_prompt(ctx)
        return _build_system_prompt(ctx)
    except Exception:  # pragma: no cover - degradação graciosa
        # Falha ao remontar não pode derrubar a validação: sem system o fix
        # volta ao comportamento anterior (cego), que ainda funciona.
        return None


def _count_blocks(text: str) -> tuple[int, int, int]:
    """Conta blocos ITEM, SOURCE e ONTOLOGY. Determinístico, sem IO."""
    import re

    return (
        len(re.findall(r"^\s*ITEM\b", text, re.MULTILINE)),
        len(re.findall(r"^\s*SOURCE\b", text, re.MULTILINE)),
        len(re.findall(r"^\s*ONTOLOGY\b", text, re.MULTILINE)),
    )


def _accept_fix(previous: str, candidate: str) -> tuple[str, bool]:
    """Rejeita uma correção que PERDE blocos em vez de consertá-los.

    O loop de correção já produziu truncagem em produção: um caso documentado
    passou de 19 ITEMs para 1, com perda do bloco SOURCE. Como a saída ainda é
    sintaticamente válida, nada no pipeline detectava a perda — o `.syn` era
    gravado silenciosamente mutilado.

    A guarda é deliberadamente conservadora: só rejeita PERDA (menos blocos de
    um tipo que já existia). Correções que mantêm ou aumentam a contagem
    passam, porque dividir um bloco malformado em dois é resultado legítimo.

    Returns:
        (texto_a_usar, aceito) — quando rejeitado, devolve `previous` intacto.
    """
    if not candidate.strip():
        return previous, False

    for prev_n, cand_n in zip(_count_blocks(previous), _count_blocks(candidate)):
        if prev_n and cand_n < prev_n:
            return previous, False
    return candidate, True


# CORREÇÃO PELO CAMINHO JSON (`json_fix`)
#
# `fix()`/`fix_async()` devolvem TEXTO Synesis: a correção roda em texto livre
# e o bloco corrigido perde as garantias do schema (enum, bundle completo,
# campos conhecidos). Passar `schema=` a eles não resolve: o retorno seria JSON
# de VALORES, que só vira bloco depois do `block_assembler`.
#
# Por isso a correção JSON entra como um gancho: o modo que gerou pelo caminho
# JSON passa `json_fix(saida_anterior, erros, temperatura) -> texto | None`,
# montado com `make_json_fix_async`/`make_json_fix` a partir do MESMO prompt de
# valores, do MESMO schema e do assembler. O gancho devolve o texto já montado;
# None (backend sem schema, JSON inválido, envelope incompleto) cai na correção
# em texto livre de antes. Sem o gancho, o comportamento é o anterior.
# Ver Estudo_Fidelidade_Template_Prompt §4.2 (P12).

JsonFix = Callable[[str, str, float], Optional[str]]
JsonFixAsync = Callable[[str, str, float], Awaitable[Optional[str]]]

_JSON_FIX_REQUEST = (
    "\n\nA previous answer for this input produced the annotations below, which "
    "the compiler rejected.\n"
    "PREVIOUS ANNOTATIONS:\n```\n{previous}\n```\n\n"
    "COMPILER ERRORS:\n{errors}\n\n"
    "Return the corrected JSON of values for this input: keep every annotation "
    "that was valid and fix only what the errors point to."
)


def json_fix_messages(messages: List[dict], previous: str, errors: str) -> List[dict]:
    """Mensagens da correção JSON: as da geração + o pedido de correção.

    O system é o da geração, byte a byte (o prefixo casa com o cache). O pedido
    vai ao fim da última mensagem do usuário, que mantém o texto-fonte.
    """
    fixed = [dict(m) for m in messages]
    fixed[-1]["content"] = fixed[-1]["content"] + _JSON_FIX_REQUEST.format(
        previous=previous, errors=errors,
    )
    fixed[-1]["cache"] = False
    return fixed


def make_json_fix(
    llm_client: "LLMClient",
    messages: List[dict],
    schema: dict,
    assemble: Callable[[dict], str],
) -> JsonFix:
    """Gancho síncrono de correção JSON (modo item). Ver nota acima."""

    def _fix(previous: str, errors: str, temperature: float) -> Optional[str]:
        data = llm_client.call_json(
            json_fix_messages(messages, previous, errors), schema,
            temperature=temperature, correction=True,
        )
        return assemble(data) if data is not None else None

    return _fix


def make_json_fix_async(
    llm_client: "LLMClient",
    messages: List[dict],
    schema: dict,
    assemble: Callable[[dict], str],
    context: Optional[tuple] = None,
) -> JsonFixAsync:
    """Gancho assíncrono de correção JSON (modos de lote). Ver nota acima."""

    async def _fix(previous: str, errors: str, temperature: float) -> Optional[str]:
        data = await llm_client.call_json_async(
            json_fix_messages(messages, previous, errors), schema,
            temperature=temperature, context=context, correction=True,
        )
        return assemble(data) if data is not None else None

    return _fix


def _run_json_fix(
    json_fix: Optional[JsonFix], previous: str, errors: str, temperature: float,
) -> Optional[str]:
    """Executa o gancho síncrono; qualquer falha devolve None (texto livre)."""
    if json_fix is None:
        return None
    try:
        candidate = json_fix(previous, errors, temperature)
    except Exception as exc:  # noqa: BLE001 — a correção em texto livre segue
        _log.warning("Correction via the JSON path failed (%s) — using free text.", exc)
        return None
    return candidate if candidate and candidate.strip() else None


async def _run_json_fix_async(
    json_fix: Optional[JsonFixAsync], previous: str, errors: str, temperature: float,
) -> Optional[str]:
    """Executa o gancho assíncrono; qualquer falha devolve None (texto livre)."""
    if json_fix is None:
        return None
    try:
        candidate = await json_fix(previous, errors, temperature)
    except Exception as exc:  # noqa: BLE001 — a correção em texto livre segue
        _log.warning("Correction via the JSON path failed (%s) — using free text.", exc)
        return None
    return candidate if candidate and candidate.strip() else None


def validate_and_fix(
    output: str,
    ctx: dict,
    llm_client: "LLMClient",
    annotation_key: str = "output.syn",
    max_tries: int = 3,
    scope: str = "item",
    json_fix: Optional[JsonFix] = None,
    generation_messages: Optional[List[dict]] = None,
    quotation_check: Optional[QuotationCheck] = None,
) -> Tuple[str, bool]:
    """Valida output via synesis.load(). Se inválido, solicita correção ao LLM.

    Com `quotation_check`, o trecho de cada ITEM também é conferido com a fonte
    dentro do laço (ver `quotation_check`): um trecho que não está na fonte, ou que
    termina num título dela, vira pedido de correção como qualquer erro.

    Com `json_fix` (ver `make_json_fix`), cada correção é pedida primeiro pelo
    caminho JSON, com o schema da geração; o texto livre fica de reserva.

    Ciclo:
        1. Valida output atual com synesis.load()
        2. Se válido → retorna (output, True)
        3. Se inválido → solicita correção com temperature escalada
        4. Repete até max_tries ou sucesso

    Warnings do compilador não bloqueiam quando o projeto não tem ONTOLOGY scope
    (projeto sem .syno definido), pois referências a ontologia são esperadas
    como ausentes nesse contexto.

    Args:
        output: Texto Synesis gerado pelo LLM.
        ctx: Contexto do projeto retornado por load_project().
        llm_client: Cliente LLM para solicitar correções.
        annotation_key: Nome virtual do arquivo para synesis.load().
        max_tries: Número máximo de tentativas de correção (padrão: 3).
        scope: "item" (blocos ITEM) ou "abstract" (SOURCE + ITEMs) — determina
            qual system prompt é reenviado nas correções.

    Returns:
        (output_final, success) — success=False se todas as tentativas falharam.
    """
    last_errors = ""
    fix_system = _fix_system_prompt(ctx, scope)
    output = _strip_markdown_fences(output)
    output = _extract_item_blocks(output)

    for attempt in range(max_tries + 1):
        try:
            result = synesis.load(
                project_content=ctx["project_content"],
                template_content=ctx["template_content"],
                annotation_contents={annotation_key: output},
                **bibliography_kwargs(ctx),
                dataset_index=ctx.get("dataset_index"),
                **until_kwargs(ctx),
            )
        except Exception as exc:
            last_errors = f"Parse error: {exc}"
            if attempt >= max_tries:
                break
            temperature = CORRECTION_TEMPERATURES[
                min(attempt, len(CORRECTION_TEMPERATURES) - 1)
            ]
            candidate = _run_json_fix(json_fix, output, last_errors, temperature)
            if candidate is None:
                raw = _strip_markdown_fences(
                    llm_client.fix(
                        output, last_errors, temperature=temperature, system=fix_system,
                        **_gen_kw(generation_messages),
                    )
                )
                candidate = _extract_item_blocks(raw) or raw
            output, accepted = _accept_fix(output, candidate)
            if not accepted:
                _log.warning(_FIX_REJECTED_MSG)
            continue

        # Considerar válido se não há erros estruturais (ignorando OrphanItem,
        # que é esperado ao validar um ITEM isolado sem o .syn completo do projeto).
        structural = _has_structural_errors(result)
        problems = [] if structural else quotation_problems(output, quotation_check)
        if not structural and not problems:
            return output, True

        if structural:
            # Falhou — diagnóstico completo (com avisos) para o registro de falha
            last_errors = result.get_diagnostics()

            # E001 não é corrigível pelo modelo: a chave é dada, não gerada.
            if _unfixable_bibref_errors(result):
                return _failure_output(output, last_errors, max_tries, bibref=True), False

            # Só ERROS vão ao modelo
            diagnostics = _fix_diagnostics(result)
        else:
            # Compila, mas o trecho não confere com a fonte
            last_errors = diagnostics = quotation_diagnostics(problems)

        # Última tentativa esgotada
        if attempt >= max_tries:
            break

        # Solicitar correção com temperature escalada
        temperature = CORRECTION_TEMPERATURES[
            min(attempt, len(CORRECTION_TEMPERATURES) - 1)
        ]
        candidate = _run_json_fix(json_fix, output, diagnostics, temperature)
        if candidate is None:
            raw = _strip_markdown_fences(
                llm_client.fix(
                    output, diagnostics, temperature=temperature, system=fix_system,
                    **_gen_kw(generation_messages),
                )
            )
            candidate = _extract_item_blocks(raw) or raw
        output, accepted = _accept_fix(output, candidate)
        if not accepted:
            _log.warning(_FIX_REJECTED_MSG)

    # Todas as tentativas falharam
    return _failure_output(output, last_errors, max_tries), False


async def validate_and_fix_async(
    output: str,
    ctx: dict,
    llm_client: "LLMClient",
    annotation_key: str = "output.syn",
    max_tries: int = 3,
    recorder: "DebugRecorder | None" = None,
    context: tuple | None = None,
    scope: str = "abstract",
    json_fix: Optional[JsonFixAsync] = None,
    generation_messages: Optional[List[dict]] = None,
    quotation_check: Optional[QuotationCheck] = None,
) -> Tuple[str, bool]:
    """Versão assíncrona de validate_and_fix() para modos de lote.

    Com `quotation_check`, o trecho de cada ITEM também é conferido com a fonte
    dentro do laço, como em `validate_and_fix`.

    Valida SOURCE + ITEM blocks via synesis.load(). Se inválido,
    solicita correção ao LLM — pelo caminho JSON quando o modo passa `json_fix`
    (ver `make_json_fix_async`), com fix_async() em texto livre de reserva.

    Args:
        output: Texto Synesis gerado pelo LLM (SOURCE + ITEMs).
        ctx: Contexto do projeto retornado por load_project().
        llm_client: Cliente LLM para solicitar correções.
        annotation_key: Nome virtual do arquivo para synesis.load().
        max_tries: Número máximo de tentativas de correção.
        recorder: DebugRecorder opcional (flag --debug). None = sem overhead.
        scope: "abstract" (SOURCE + ITEMs — padrão dos modos de lote) ou "item"
            (apenas blocos ITEM, ex.: document/refine). Determina qual system
            prompt é reenviado nas correções.

    Returns:
        (output_final, success) — success=False se todas as tentativas falharam.
    """
    last_errors = ""
    fix_system = _fix_system_prompt(ctx, scope)
    output = _strip_markdown_fences(output)
    extracted = _extract_annotation_blocks(output)
    if extracted:
        output = extracted

    for attempt in range(max_tries + 1):
        try:
            result = synesis.load(
                project_content=ctx["project_content"],
                template_content=ctx["template_content"],
                annotation_contents={annotation_key: output},
                **bibliography_kwargs(ctx),
                dataset_index=ctx.get("dataset_index"),
                **until_kwargs(ctx),
            )
        except Exception as exc:
            last_errors = f"Parse error: {exc}"
            if recorder is not None:
                recorder.record_validation(
                    attempt=attempt, submitted=output, success=False,
                    diagnostics=[], raw_diagnostic=last_errors, context=context,
                )
            if attempt >= max_tries:
                break
            temperature = CORRECTION_TEMPERATURES[
                min(attempt, len(CORRECTION_TEMPERATURES) - 1)
            ]
            candidate = await _run_json_fix_async(json_fix, output, last_errors, temperature)
            if candidate is None:
                raw = _strip_markdown_fences(
                    await llm_client.fix_async(
                        output, last_errors, temperature=temperature, context=context,
                        system=fix_system, **_gen_kw(generation_messages),
                    )
                )
                candidate = _extract_annotation_blocks(raw) or raw
            output, accepted = _accept_fix(output, candidate)
            if not accepted:
                _log.warning(_FIX_REJECTED_MSG)
            continue

        structural = _has_structural_errors(result)
        problems = [] if structural else quotation_problems(output, quotation_check)
        if not structural and not problems:
            if recorder is not None:
                recorder.record_validation(
                    attempt=attempt, submitted=output, success=True,
                    diagnostics=[], context=context,
                )
            return output, True

        if structural:
            last_errors = result.get_diagnostics()
            if recorder is not None:
                from synesis_coder.debug_log import translate_diagnostics
                recorder.record_validation(
                    attempt=attempt, submitted=output, success=False,
                    diagnostics=translate_diagnostics(result), raw_diagnostic=last_errors,
                    context=context,
                )

            # E001 não é corrigível pelo modelo: a chave é dada, não gerada.
            if _unfixable_bibref_errors(result):
                return _failure_output(output, last_errors, max_tries, bibref=True), False

            # Só ERROS vão ao modelo de correção (ver _fix_diagnostics)
            diagnostics = _fix_diagnostics(result)
        else:
            # Compila, mas o trecho não confere com a fonte
            last_errors = diagnostics = quotation_diagnostics(problems)
            if recorder is not None:
                recorder.record_validation(
                    attempt=attempt, submitted=output, success=False,
                    diagnostics=[], raw_diagnostic=last_errors, context=context,
                )

        if attempt >= max_tries:
            break

        temperature = CORRECTION_TEMPERATURES[
            min(attempt, len(CORRECTION_TEMPERATURES) - 1)
        ]
        candidate = await _run_json_fix_async(json_fix, output, diagnostics, temperature)
        if candidate is None:
            raw = _strip_markdown_fences(
                await llm_client.fix_async(
                    output, diagnostics, temperature=temperature, context=context,
                    system=fix_system, **_gen_kw(generation_messages),
                )
            )
            candidate = _extract_annotation_blocks(raw) or raw
        output, accepted = _accept_fix(output, candidate)
        if not accepted:
            _log.warning(_FIX_REJECTED_MSG)

    return _failure_output(output, last_errors, max_tries), False


def split_valid_items(
    item_blocks: List[str],
    ctx: dict,
    annotation_key: str = "output.syn",
    quotation_check: Optional[QuotationCheck] = None,
) -> Tuple[List[str], List[str]]:
    """Separa os ITEMs válidos dos inválidos de um bloco que não validou (K4).

    Esgotadas as correções, um ITEM inválido derrubava o bloco inteiro: os ITEMs
    corretos iam para o `.rejected` junto com ele. Aqui cada ITEM é validado SOZINHO,
    com as mesmas regras do laço (compilador e, se houver, conferência do trecho);
    os válidos seguem, só os inválidos ficam de fora.

    Os sobreviventes são validados de novo juntos, para não aceitar ITEMs que só eram
    válidos por causa de um removido. Se o conjunto não validar, nada é aceito: o
    comportamento antigo (o bloco inteiro fica de fora) é o limite seguro.

    Sem chamada ao modelo. Não decide nada sobre erro de SOURCE ou de projeto: um erro
    que atinge todos os ITEMs (ex.: um campo obrigatório que o template exige e nenhum
    ITEM traz) deixa todos de fora.

    Returns:
        (válidos, descartados), na ordem original.
    """
    stem = annotation_key[:-4] if annotation_key.endswith(".syn") else annotation_key

    def is_valid(text: str, key: str) -> bool:
        try:
            result = synesis.load(
                project_content=ctx["project_content"],
                template_content=ctx["template_content"],
                annotation_contents={key: text},
                **bibliography_kwargs(ctx),
                dataset_index=ctx.get("dataset_index"),
                **until_kwargs(ctx),
            )
        except Exception:
            return False
        if _has_structural_errors(result):
            return False
        return not quotation_problems(text, quotation_check)

    kept: List[str] = []
    dropped: List[str] = []
    for index, block in enumerate(item_blocks):
        if is_valid(block, f"{stem}_item{index}.syn"):
            kept.append(block)
        else:
            dropped.append(block)

    if kept and not is_valid("\n\n".join(kept), f"{stem}_kept.syn"):
        return [], list(item_blocks)
    return kept, dropped


def _fix_diagnostics(result) -> str:
    """Diagnóstico enviado ao modelo de correção: só os ERROS, formato detalhado.

    Avisos nunca vão ao modelo. O validador de anotações não recebe a ontologia,
    então todo código gera UndefinedCode — inclusive os que existem no .syno.
    Na rodada da Kely (face85, 2026-09-28) o modelo leu esses avisos como erros
    e apagou as chains "para evitar erros de validação": 269 de 347 ITEMs
    ficaram sem chain. Avisos continuam no log, no --debug e no bloco de falha.
    """
    lines = ["=== ERRORS ==="]
    for err in result.validation_result.errors:
        lines.append(err.to_diagnostic())
        lines.append("")
    return "\n".join(lines)


def _unfixable_bibref_errors(result) -> list:
    """E001 (referência fora da bibliografia) na saída de um laço de anotação.

    A chave do registro é dada pela campanha (--input/--bibref), não gerada. Um
    E001 aqui significa configuração errada ou modelo trocando a chave — e o
    diagnóstico traz "chaves similares", que o modelo adota: na rodada da Kely,
    47 de 47 trocas foram exatamente a 1ª sugestão, e os registros passaram como
    OK atribuídos a outros artigos. Por isso o E001 nunca vai ao modelo.
    """
    try:
        from synesis.ast.results import UnregisteredSource
    except ImportError:  # pragma: no cover - compilador sem a classe
        return []
    return [e for e in result.validation_result.errors if isinstance(e, UnregisteredSource)]


def _failure_output(output: str, diagnostics: str, max_tries: int, *, bibref: bool = False) -> str:
    """Saída comentada de um registro que não validou."""
    if bibref:
        header = (
            "# ERROR: reference outside the project bibliography — not fixable by the model.\n"
            "# The record key is given by the campaign; changing it would attribute the text to another\n"
            "# source. Check the INCLUDE BIBLIOGRAPHY of the .synp.\n"
            "# Diagnostic:\n"
        )
    else:
        header = (
            f"# ERROR: validation failed after {max_tries} attempt(s)\n"
            f"# Last diagnostic:\n"
        )
    commented = "\n".join(f"# {line}" for line in diagnostics.splitlines())
    return header + commented + "\n\n" + output


def _has_structural_errors(result) -> bool:
    """Retorna True se houver erros estruturais (excluindo OrphanItem).

    OrphanItem (ITEM sem SOURCE correspondente) é esperado ao validar um ITEM
    isolado no modo item — o SOURCE existe nas anotações do projeto mas não é
    carregado para evitar estourar o TPM da API.

    Outros erros de validação (sintaxe, campos inválidos, relações inválidas)
    são estruturais e impedem o uso do output.
    """
    try:
        from synesis.ast.results import OrphanItem
    except ImportError:
        # Se OrphanItem não existe nesta versão do compilador, usar has_errors()
        return result.has_errors()

    # UndeclaredConcept (SYNESIS_E101, synesis >= 0.15): conceito citado num CODE
    # do ONTOLOGY sem bloco. Validando UM bloco isolado, os demais conceitos não
    # estão carregados; a referência é conferida na validação do conjunto
    # (ontology_publish.validate_changes), com o projeto inteiro.
    structural_errors = [
        err for err in result.validation_result.errors
        if not isinstance(err, OrphanItem)
        and getattr(err, "CODE", "") != "SYNESIS_E101"
    ]
    return len(structural_errors) > 0


def _extract_item_blocks(text: str) -> str:
    """Extrai apenas os blocos ITEM...END ITEM do output do LLM.

    O LLM às vezes gera blocos ONTOLOGY, SOURCE ou outros junto com os ITEMs.
    Esta função descarta tudo que não seja ITEM, preservando apenas o conteúdo
    que o modo item deve produzir.

    Retorna string com os blocos ITEM concatenados, ou string vazia se nenhum
    bloco ITEM for encontrado (o chamador deve usar o output original nesse caso).
    """
    import re

    pattern = re.compile(
        r"^ITEM\s+@\S+.*?^END ITEM",
        re.MULTILINE | re.DOTALL,
    )
    blocks = pattern.findall(text)
    if not blocks:
        return ""
    return "\n\n".join(block.strip() for block in blocks)


def _extract_annotation_blocks(text: str) -> str:
    """Extrai blocos SOURCE e ITEM do output do LLM para o modo abstract.

    Preserva SOURCE...END SOURCE e ITEM...END ITEM, descartando
    ONTOLOGY, PROJECT, TEMPLATE ou qualquer outro tipo de bloco.

    Retorna string com os blocos concatenados, ou string vazia se nenhum
    bloco for encontrado.
    """
    import re

    pattern = re.compile(
        r"^(?:SOURCE|ITEM)\s+@\S+.*?^END (?:SOURCE|ITEM)",
        re.MULTILINE | re.DOTALL,
    )
    blocks = pattern.findall(text)
    if not blocks:
        return ""
    return "\n\n".join(block.strip() for block in blocks)


def _ontology_load_kwargs(ctx: dict, ontology_key: str, output: str) -> dict:
    """Argumentos de synesis.load() para validar UMA entrada ONTOLOGY.

    Só projeto e template: as anotações e a bibliografia não mudam a validação
    de uma entrada ONTOLOGY e custavam caro. No Social Acceptance 2.0 (453
    anotações) cada carga levava 2,3–3,3 s contra 0,02 s, repetida a cada
    conceito e síncrona (bloqueava as chamadas concorrentes). Em 80 entradas
    reais (Social Acceptance OTIC e synesis_nt) e em 5 tipos de erro
    (campo inexistente, ORDERED inválido, campo obrigatório ausente, sintaxe),
    as duas cargas aprovaram e rejeitaram exatamente as mesmas entradas.
    """
    return {
        "project_content": ctx["project_content"],
        "template_content": ctx["template_content"],
        "ontology_contents": {ontology_key: output},
        "dataset_index": ctx.get("dataset_index"),
    }


def validate_ontology_entry(
    output: str,
    ctx: dict,
    llm_client: "LLMClient",
    ontology_key: str = "output.syno",
    max_tries: int = 3,
    generation_messages: Optional[List[dict]] = None,
) -> Tuple[str, bool]:
    """Valida uma entrada ONTOLOGY via synesis.load(). Se inválida, solicita correção.

    Valida a entrada só contra o projeto e o template (`_ontology_load_kwargs`).

    Args:
        output: Texto Synesis com o bloco ONTOLOGY gerado pelo LLM.
        ctx: Contexto do projeto retornado por load_project().
        llm_client: Cliente LLM para solicitar correções.
        ontology_key: Nome virtual do arquivo .syno para synesis.load().
        max_tries: Número máximo de tentativas de correção (padrão: 3).

    Returns:
        (output_final, success) — success=False se todas as tentativas falharam.
    """
    last_errors = ""
    fix_system = _fix_system_prompt(ctx, "ontology")
    output = _strip_markdown_fences(output)
    extracted = _extract_ontology_blocks(output)
    if extracted:
        output = extracted

    for attempt in range(max_tries + 1):
        try:
            result = synesis.load(**_ontology_load_kwargs(ctx, ontology_key, output))
        except Exception as exc:
            last_errors = f"Parse error: {exc}"
            if attempt >= max_tries:
                break
            temperature = CORRECTION_TEMPERATURES[
                min(attempt, len(CORRECTION_TEMPERATURES) - 1)
            ]
            raw = _strip_markdown_fences(
                llm_client.fix(
                    output, last_errors, temperature=temperature, system=fix_system,
                    **_gen_kw(generation_messages),
                )
            )
            candidate = _extract_ontology_blocks(raw) or raw
            output, accepted = _accept_fix(output, candidate)
            if not accepted:
                _log.warning(_FIX_REJECTED_MSG)
            continue

        if not _has_structural_errors(result):
            return output, True

        last_errors = result.get_diagnostics()

        if attempt >= max_tries:
            break

        temperature = CORRECTION_TEMPERATURES[
            min(attempt, len(CORRECTION_TEMPERATURES) - 1)
        ]
        raw = _strip_markdown_fences(
            llm_client.fix(
                output, _fix_diagnostics(result), temperature=temperature, system=fix_system,
                **_gen_kw(generation_messages),
            )
        )
        candidate = _extract_ontology_blocks(raw) or raw
        output, accepted = _accept_fix(output, candidate)
        if not accepted:
            _log.warning(_FIX_REJECTED_MSG)

    error_header = (
        f"# ERROR: validation failed after {max_tries} attempt(s)\n"
        f"# Last diagnostic:\n"
    )
    commented_errors = "\n".join(f"# {line}" for line in last_errors.splitlines())
    return error_header + commented_errors + "\n\n" + output, False


async def validate_ontology_entry_async(
    output: str,
    ctx: dict,
    llm_client: "LLMClient",
    ontology_key: str = "output.syno",
    max_tries: int = 3,
    generation_messages: Optional[List[dict]] = None,
) -> Tuple[str, bool]:
    """Versão assíncrona de validate_ontology_entry()."""
    last_errors = ""
    fix_system = _fix_system_prompt(ctx, "ontology")
    output = _strip_markdown_fences(output)
    extracted = _extract_ontology_blocks(output)
    if extracted:
        output = extracted

    for attempt in range(max_tries + 1):
        try:
            result = synesis.load(**_ontology_load_kwargs(ctx, ontology_key, output))
        except Exception as exc:
            last_errors = f"Parse error: {exc}"
            if attempt >= max_tries:
                break
            temperature = CORRECTION_TEMPERATURES[
                min(attempt, len(CORRECTION_TEMPERATURES) - 1)
            ]
            raw = _strip_markdown_fences(
                await llm_client.fix_async(
                    output, last_errors, temperature=temperature, system=fix_system,
                    **_gen_kw(generation_messages),
                )
            )
            candidate = _extract_ontology_blocks(raw) or raw
            output, accepted = _accept_fix(output, candidate)
            if not accepted:
                _log.warning(_FIX_REJECTED_MSG)
            continue

        if not _has_structural_errors(result):
            return output, True

        last_errors = result.get_diagnostics()

        if attempt >= max_tries:
            break

        temperature = CORRECTION_TEMPERATURES[
            min(attempt, len(CORRECTION_TEMPERATURES) - 1)
        ]
        raw = _strip_markdown_fences(
            await llm_client.fix_async(
                output, _fix_diagnostics(result), temperature=temperature, system=fix_system,
                **_gen_kw(generation_messages),
            )
        )
        candidate = _extract_ontology_blocks(raw) or raw
        output, accepted = _accept_fix(output, candidate)
        if not accepted:
            _log.warning(_FIX_REJECTED_MSG)

    error_header = (
        f"# ERROR: validation failed after {max_tries} attempt(s)\n"
        f"# Last diagnostic:\n"
    )
    commented_errors = "\n".join(f"# {line}" for line in last_errors.splitlines())
    return error_header + commented_errors + "\n\n" + output, False


def _extract_ontology_blocks(text: str) -> str:
    """Extrai apenas os blocos ONTOLOGY...END ONTOLOGY do output do LLM."""
    import re

    pattern = re.compile(
        r"^ONTOLOGY\s+\S+.*?^END ONTOLOGY",
        re.MULTILINE | re.DOTALL,
    )
    blocks = pattern.findall(text)
    if not blocks:
        return ""
    return "\n\n".join(block.strip() for block in blocks)


def _strip_markdown_fences(text: str) -> str:
    """Limpa o output do LLM: remove fences markdown e canoniza a indentação.

    LLMs frequentemente envolvem o output em ```...``` mesmo quando instruídos
    a não fazê-lo. Esta função remove esses delimitadores para que o compilador
    Synesis receba texto limpo.

    Também normaliza a indentação dos blocos (`normalize_indentation`): a forma
    do bloco é responsabilidade do Python, não do modelo. No caminho JSON o
    `block_assembler` já garante isso por construção; aqui a mesma garantia
    alcança o caminho de texto livre, onde o LLM digita o bloco inteiro. Sem
    isso, um modelo que esquece de indentar perde o registro por erro de parse
    — medido em produção com `inclusionai/ling-2.6-flash`.

    Tira também o rótulo (`ITEM @ref AS rótulo`) que o modelo tenha escrito: só a pessoa
    escreve rótulos (SEP-0004). O `refine` devolve o do ITEM original depois da validação.

    É o ponto de passagem obrigatório de todo texto que chega ao validador
    (12 sítios), o que torna a normalização universal sem tocar em cada laço.
    """
    import re

    from synesis_coder.block_assembler import normalize_indentation
    from synesis_coder.item_structure import with_item_label

    # Remove ``` ou ```synesis ou ```syn (com ou sem newline após)
    stripped = re.sub(r"^```[a-zA-Z]*\n?", "", text.strip())
    stripped = re.sub(r"\n?```$", "", stripped.strip())
    return with_item_label(normalize_indentation(stripped.strip()), None)
