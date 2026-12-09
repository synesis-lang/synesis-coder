"""Servidor MCP do synesis-coder (ponto 1 do Estudo_Coder_Nativo_para_Agentes).

`synesis-coder mcp` inicia um servidor MCP (stdio) fino sobre `synesis_coder.api`, para que
qualquer cliente MCP (Claude Desktop, outro orquestrador) descubra e use o coder sem a Skill.

Ferramentas:
- `project_info`: template (campos por tipo), fontes, conceitos e estado do codebook; leitura.
- `prompt`: o prompt que seria enviado para uma referência; leitura.
- `run_abstract`, `run_document`, `run_dataset`: rodam o modo e devolvem o resumo da execução.
- `status`: progresso ou resumo de uma execução (lê `units.jsonl`); leitura.
- `schema`: os esquemas publicados das saídas; leitura.

Regras:
- **Nunca escreve nas anotações do projeto.** A pasta de saída tem de ficar FORA da pasta do
  projeto (um INCLUDE de pasta compilaria a saída). Aceitar continua sendo do pesquisador.
- **Teto obrigatório:** toda execução recebe `budget_tokens` (ponto 4); sem ele, é recusada.
- **Uma operação por vez** neste processo (o teto, o relatório e o ambiente do projeto são
  por processo); cancelar uma execução só libera a vez quando o trabalho termina de fato.
- **Ambiente isolado por projeto:** cada operação parte do ambiente do servidor + `.env` do
  projeto, e volta ao ambiente do servidor ao terminar.
- **Credenciais só pelo ambiente** do servidor (ou o `.env` do projeto), nunca como argumento.
- **Erros pelo protocolo:** uma falha da ferramenta volta com `isError=true` (MCP, "tool
  execution errors"). O texto do resultado é o prefixo do SDK (`Error executing tool <nome>: `)
  seguido do objeto de erro estruturado em JSON (esquema `error`): o JSON começa no primeiro `{`. Execução que atinge o teto NÃO é erro: devolve o resumo, com `error` C040 informativo e
  as tarefas restantes pendentes (`resume=true` continua).
- **Progresso:** as execuções mandam `notifications/progress` (tarefas registradas / esperadas)
  quando o cliente envia um `progressToken`; sem ele, a ferramenta `status` lê o mesmo dado.
- **Anotações:** as ferramentas de leitura declaram `readOnlyHint`; as execuções declaram
  `destructiveHint` (sobrescrevem saídas anteriores na pasta de saída) e `openWorldHint` (chamam
  um modelo externo).

Compatibilidade (declarada e testada): protocolo MCP `2025-11-25`, pelo SDK Python `mcp`
1.27.x (extra `[mcp]`: `mcp>=1.27,<2`), transporte stdio. A revisão `2026-07-28` (metadados por
requisição, descoberta sem o handshake antigo) NÃO é suportada: o SDK usado não a implementa.
Ver `MCP_PROTOCOL_VERSIONS` e `tests/test_mcp_protocol.py`.

Dependência opcional: `pip install "synesis-coder[mcp]"`.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

# O Pydantic (usado pelo SDK MCP para os esquemas de saída) só aceita o TypedDict de `typing`
# a partir do Python 3.12; o pacote suporta 3.10+. O de `typing_extensions` vale em todos.
try:
    from typing_extensions import TypedDict
except ImportError:  # pragma: no cover - o extra [mcp] instala typing_extensions
    from typing import TypedDict

from synesis_coder import budget
from synesis_coder.errors import CoderError, classify

# Versões do protocolo MCP declaradas e testadas (ver o docstring do módulo).
MCP_PROTOCOL_VERSIONS = ("2025-11-25",)
MCP_SDK_REQUIREMENT = "mcp>=1.27,<2"
_PROGRESS_EVERY = 2.0  # segundos entre notificações de progresso de uma execução


# --- formas de saída das ferramentas (geram o outputSchema anunciado) ----------------------

class CodebookInfo(TypedDict):
    max_cards: int
    cards: int
    fields_with_examples: List[str]


class ProjectInfo(TypedDict):
    project: str
    fields: Dict[str, Dict[str, str]]
    required_item: List[str]
    sources: int
    annotation_files: int
    concepts: int
    codebook: CodebookInfo


class PromptResult(TypedDict):
    messages: List[Dict[str, Any]]


class RunResult(TypedDict):
    summary: Dict[str, Any]
    text: Optional[str]
    error: Optional[Dict[str, Any]]


_RUN_LOCK: Optional[asyncio.Lock] = None
# Ambiente do processo no início do servidor. Cada operação parte dele e volta a ele: o `.env`
# de um projeto nunca vaza para o seguinte (achado 3 da revisão de 2026-12-09).
_BASE_ENV: Optional[Dict[str, str]] = None


def _lock() -> asyncio.Lock:
    global _RUN_LOCK
    if _RUN_LOCK is None:
        _RUN_LOCK = asyncio.Lock()
    return _RUN_LOCK


def _base_env() -> Dict[str, str]:
    global _BASE_ENV
    if _BASE_ENV is None:
        _BASE_ENV = dict(os.environ)
    return _BASE_ENV


def _reset_env() -> None:
    base = _base_env()  # capturar ANTES de limpar: na primeira chamada a base é o ambiente atual
    os.environ.clear()
    os.environ.update(base)


def _enter_project(path: Path, extra: Optional[Dict[str, str]] = None) -> None:
    """Ambiente = base do servidor + `.env` do projeto (+ extras, como o teto)."""
    from synesis_coder import api

    _reset_env()
    api.load_project_env(path)
    os.environ.update(extra or {})


def _err(exc: BaseException) -> Dict[str, Any]:
    return {"error": classify(exc)}


def _outside_project(project: Path, output: Path) -> None:
    proj_dir = project.resolve().parent
    out = output.resolve()
    if out == proj_dir or proj_dir in out.parents:
        raise CoderError(f"output folder {out} is inside the project folder {proj_dir}; choose a folder "
                         "outside it (accepting annotations into the project is the researcher's step)",
                         code="C003")


# --- ferramentas (funções simples: testáveis sem o transporte MCP) ----------------------
# Operações que dependem do ambiente do projeto passam pela mesma trava das execuções: uma
# consulta nunca troca o ambiente sob uma execução em andamento.

async def tool_project_info(project: str) -> Dict[str, Any]:
    """Template, fontes, conceitos e codebook de um projeto (sem chamar o modelo)."""
    async with _lock():
        try:
            from synesis_coder import codebook
            from synesis_coder.project_loader import load_project

            path = Path(project)
            _enter_project(path)
            ctx = load_project(path, load_annotations=True)
            fields = {scope: {k: v.type.name for k, v in (ctx.get(f"{scope}_fields") or {}).items()}
                      for scope in ("source", "item", "ontology")}
            cards, examples = codebook.for_prompt(ctx)
            return {
                "project": str(path.resolve()), "fields": fields,
                "required_item": list(ctx.get("required_item") or []),
                "sources": len(ctx.get("bib_keys") or []),
                "annotation_files": len(ctx.get("annotation_contents") or {}),
                "concepts": len((ctx.get("code_index") or {}).get("codes", [])),
                "codebook": {"max_cards": codebook.max_cards(), "cards": cards.count("\n- "),
                             "fields_with_examples": sorted(examples)},
            }
        except Exception as exc:
            return _err(exc)
        finally:
            _reset_env()


async def tool_prompt(project: str, bibref: str, text: str = "") -> Dict[str, Any]:
    """O prompt (mensagens) que o modo abstract enviaria para `bibref` com o texto dado."""
    async with _lock():
        try:
            from synesis_coder import api, codebook
            from synesis_coder.project_loader import load_project
            from synesis_coder.prompt_builder import build_abstract_values_prompt

            path = Path(project)
            _enter_project(path)
            ctx = load_project(path, load_annotations=True)
            codebook.exclude(ctx, [bibref])
            if not text:
                bib = "\n".join((ctx.get("bib_contents") or {}).values()) or ctx.get("bib_content") or ""
                text = api.extract_abstract_from_bib(bibref, bib) or ""
            return {"messages": build_abstract_values_prompt(ctx, bibref, text)}
        except Exception as exc:
            return _err(exc)
        finally:
            _reset_env()


def tool_status(project: Optional[str] = None, run_id: Optional[str] = None,
                run_dir: Optional[str] = None) -> Dict[str, Any]:
    """Progresso (durante) ou resumo (depois) de uma execução; `in_progress` diz qual.

    Formato: o esquema publicado `summary` (ferramenta `schema`, nome "summary").
    """
    try:
        from synesis_coder import run_state

        return run_state.status(Path(project) if project else None, run_id,
                                run_dir=Path(run_dir) if run_dir else None)
    except Exception as exc:
        return _err(exc)


def tool_schema(name: str) -> Dict[str, Any]:
    """Esquema publicado (JSON Schema 2020-12): unit, summary, error ou json-output."""
    try:
        from synesis_coder.json_schemas import schema

        return schema(name)
    except Exception as exc:
        return _err(exc)


ProgressFn = Callable[[float, Optional[float], Optional[str]], Awaitable[None]]


async def _report_progress(progress: Optional[ProgressFn], run_dir: Optional[Path]) -> None:
    """Notifica tarefas registradas / esperadas de uma execução (lê `units.jsonl` de `run_dir`)."""
    from synesis_coder import run_state

    if progress is None or run_dir is None:
        return
    try:
        st = run_state.status(run_dir=run_dir)
        done, total = st.get("tasks_recorded", 0), st.get("tasks_expected", 0)
        await progress(float(done), float(total) if total else None, f"{done}/{total} task(s) recorded")
    except Exception:  # progresso é informativo: nunca derruba a execução
        pass


async def _run(fn_name: str, project: str, output: str, budget_tokens: int, kwargs: Dict[str, Any],
               progress: Optional[ProgressFn] = None) -> Dict[str, Any]:
    """Roda um modo numa thread (o modo usa asyncio.run), com teto e sem tocar no projeto.

    Cancelamento (achado 2 da revisão de 2026-12-09): cancelar a chamada MCP não encerra a
    thread do modo. Por isso a trava e o ambiente (com o teto) só são liberados quando a thread
    termina de fato, e não quando a chamada é cancelada: o trabalho em andamento nunca roda sem
    teto, e uma segunda execução não começa ao lado dele.
    """
    from synesis_coder import api, run_state

    try:
        if not isinstance(budget_tokens, int) or budget_tokens <= 0:
            raise CoderError("budget_tokens is required and must be a positive integer: every run "
                             "started from MCP has a token cap", code="C003")
        path = Path(project)
        _outside_project(path, Path(output))
    except Exception as exc:
        return _err(exc)
    lock = _lock()
    await lock.acquire()
    released = False

    def _release(_fut: Any = None) -> None:
        nonlocal released
        if not released:
            released = True
            _reset_env()
            lock.release()

    try:
        _enter_project(path, {budget.ENV_TOKENS: str(budget_tokens)})
    except Exception as exc:
        _release()
        return _err(exc)
    run_state.LAST_SUMMARY = None
    work = asyncio.ensure_future(asyncio.to_thread(getattr(api, fn_name), path, **kwargs))
    last_dir: Optional[Path] = None
    try:
        # asyncio.wait não cancela `work` quando esta espera é cancelada (mesma garantia do
        # shield) e permite notificar o progresso enquanto a thread trabalha.
        while True:
            done, _ = await asyncio.wait({work}, timeout=_PROGRESS_EVERY)
            # a pasta some de CURRENT_RUN_DIR quando o relatório fecha: guardar a última vista
            last_dir = run_state.CURRENT_RUN_DIR or last_dir
            if done:
                break
            await _report_progress(progress, last_dir)
        text = work.result()
    except asyncio.CancelledError:
        if work.done():
            _release()
        else:
            work.add_done_callback(_release)  # libera quando a thread terminar
        raise
    except Exception as exc:
        _release()
        return _err(exc)
    summary: Dict[str, Any] = dict(run_state.LAST_SUMMARY or {})
    _release()
    await _report_progress(progress, last_dir)  # a notificação final: n de n
    result: Dict[str, Any] = {"summary": summary, "text": text[-2000:] if isinstance(text, str) else None,
                              "error": None}
    if (summary.get("budget") or {}).get("exceeded"):
        from synesis_coder.errors import make

        result["error"] = make("C040", "the token budget of this run was reached; call again with "
                               "resume=true to continue the remaining references", **summary["budget"])
    return result


async def tool_run_abstract(project: str, bib: str, output_dir: str, budget_tokens: int,
                            concurrent: int = 3, verify: bool = False, resume: bool = False,
                            _progress: Optional[ProgressFn] = None) -> Dict[str, Any]:
    """Codifica os resumos de um .bib (um .syn por referência em output_dir, fora do projeto).

    resume=true pula as referências já concluídas em output_dir: é como continuar depois de
    atingir o teto, com um novo teto para o que falta.
    """
    return await _run("process_abstract", project, output_dir, budget_tokens,
                      {"bib_path": Path(bib), "output_dir": Path(output_dir), "concurrent": concurrent,
                       "per_reference": True, "overwrite": True, "cooldown": 0, "verify": verify,
                       "resume": resume}, _progress)


async def tool_run_document(project: str, bibref: str, input_file: str, output_file: str,
                            budget_tokens: int, concurrent: int = 3,
                            _progress: Optional[ProgressFn] = None) -> Dict[str, Any]:
    """Codifica um documento longo de uma referência (output_file fora do projeto)."""
    return await _run("process_document", project, output_file, budget_tokens,
                      {"bibref": bibref, "input_path": Path(input_file), "output_path": Path(output_file),
                       "concurrent": concurrent, "overwrite": True}, _progress)


async def tool_run_dataset(project: str, output_dir: str, budget_tokens: int, concurrent: int = 3,
                           dataset_glob: Optional[str] = None,
                           _progress: Optional[ProgressFn] = None) -> Dict[str, Any]:
    """Codifica os registros do dataset do projeto (um .syn por registro em output_dir)."""
    return await _run("process_dataset", project, output_dir, budget_tokens,
                      {"output_dir": Path(output_dir), "concurrent": concurrent, "dataset_glob": dataset_glob},
                      _progress)


def _is_failure(result: Any) -> bool:
    """Resultado que é só um erro (a ferramenta não fez o seu trabalho)."""
    return isinstance(result, dict) and set(result) == {"error"}


def _register(server: Any, fn: Callable[..., Any], name: str, out_type: Any, annotations: Any) -> None:
    """Registra `fn` com isError pelo protocolo, outputSchema de `out_type` e progresso nativo.

    Falha (resultado só com `error`) vira `ToolError`, que o SDK devolve com `isError=true`; o
    texto é o objeto de erro em JSON. Execuções recebem o `Context` do SDK para notificar o
    progresso; o parâmetro interno `_progress` não aparece no esquema de entrada.
    """
    import typing

    from mcp.server.fastmcp import Context
    from mcp.server.fastmcp.exceptions import ToolError

    sig = inspect.signature(fn)
    # anotações como objetos (o módulo usa `from __future__ import annotations`: viriam como texto)
    resolved = typing.get_type_hints(fn)
    params = [p.replace(annotation=resolved.get(n, p.annotation))
              for n, p in sig.parameters.items() if n != "_progress"]
    takes_progress = "_progress" in sig.parameters
    if takes_progress:
        params.append(inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, default=None,
                                        annotation=Optional[Context]))

    async def wrapper(**kwargs: Any) -> Any:
        ctx = kwargs.pop("ctx", None)
        if takes_progress and ctx is not None:
            kwargs["_progress"] = ctx.report_progress
        result = fn(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        if _is_failure(result):
            raise ToolError(json.dumps(result["error"], ensure_ascii=False))
        return result

    functools.update_wrapper(wrapper, fn)
    wrapper.__dict__.pop("__wrapped__", None)  # o SDK lê a assinatura abaixo, não a original
    wrapper.__signature__ = sig.replace(parameters=params, return_annotation=out_type)  # type: ignore[attr-defined]
    hints = {p.name: p.annotation for p in params}
    hints["return"] = out_type
    wrapper.__annotations__ = hints
    server.tool(name=name, description=(fn.__doc__ or "").strip(), annotations=annotations,
                structured_output=True)(wrapper)


def build_server():
    """O servidor FastMCP com as ferramentas registradas."""
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
    except ImportError as exc:  # dependência opcional
        raise CoderError(f'the MCP server needs the optional dependency: pip install "synesis-coder[mcp]" '
                         f"({MCP_SDK_REQUIREMENT})", code="C003") from exc

    server = FastMCP(
        "synesis-coder",
        instructions=(
            "Qualitative coding with the Synesis language. Read project_info first. Runs never write "
            "into the project: give an output folder outside it, and always a budget_tokens cap "
            "(total tokens of the run, not the output of one call). "
            "Accepting annotations into the project is the researcher's decision. "
            f"Protocol revisions supported: {', '.join(MCP_PROTOCOL_VERSIONS)}."
        ),
    )
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    run = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)
    for fn, name, out, ann in (
        (tool_project_info, "project_info", ProjectInfo, read),
        (tool_prompt, "prompt", PromptResult, read),
        (tool_status, "status", Dict[str, Any], read),
        (tool_schema, "schema", Dict[str, Any], read),
        (tool_run_abstract, "run_abstract", RunResult, run),
        (tool_run_document, "run_document", RunResult, run),
        (tool_run_dataset, "run_dataset", RunResult, run),
    ):
        _register(server, fn, name, out, ann)
    return server


def _warm_imports() -> None:
    """Importa os módulos pesados ANTES de o transporte stdio começar a ler.

    No Windows, carregar extensões C (numpy, via o compilador `synesis`) enquanto outro thread
    está bloqueado lendo o stdin trava o processo: a inicialização da DLL disputa uma trava de
    E/S com a leitura. Medido em 2026-12-09: a primeira ferramenta que importava a API ficava
    parada para sempre em `numpy._core.multiarray`. Importar tudo antes evita o impasse.
    """
    import synesis_coder.api  # noqa: F401
    import synesis_coder.modes.critique_mode  # noqa: F401
    import synesis_coder.project_loader  # noqa: F401
    import synesis_coder.prompt_builder  # noqa: F401
    import synesis_coder.verify  # noqa: F401


def main() -> None:
    _warm_imports()
    _base_env()  # o ambiente de partida de todas as operações
    build_server().run()  # transporte stdio
