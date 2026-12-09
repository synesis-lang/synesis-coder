"""Interface pública para agentes e ferramentas que dirigem o synesis-coder (A10, 0.16.0).

Quem roda o coder de fora (a `synesis-skill`, um orquestrador, um script) deve importar
daqui, e não de módulos internos. Antes de rodar um modo, chame
`load_project_env(projeto)`: a API não carrega o `.env` do projeto sozinha (a CLI sim). Os nomes abaixo são estáveis dentro de uma mesma
`API_VERSION`: uma mudança que quebre quem os usa sobe a versão e entra no CHANGELOG.

Modos (todos aceitam `client=`, um cliente de modelo injetado; ver `InjectedClient`):
    process_abstract, process_dataset, process_document, process_ontology, process_item

Correção e leitura de respostas (para um cliente que não chama o modelo, como o handoff):
    build_fix_messages(previous_output, errors, system=None, generation_messages=None)
    parse_json_response(text)

Texto-fonte:
    read_document, clean_document, extract_abstract_from_bib, locate_excerpt,
    quotation_fields, item_quotation

Relatório de execução (A8):
    run_status(project_path, run_id=None), read_run(run_dir), list_runs(project_path)

Cliente de fila (outro agente responde no lugar do modelo; protocolo em `queue_client.py`):
    QueueClient(pasta), PendingRequest

Esquemas publicados das saídas (JSON Schema 2020-12): `SCHEMA_NAMES`, `get_schema(nome)`.

Outros: TokenUsage, altered_guideline_lines, InputsChanged, NoAnnotation, LLMClient (para
subclasses que registram chamadas).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Protocol

from synesis_coder.evidence import (
    extract_abstract_from_bib,
    item_quotation,
    locate_excerpt,
    quotation_fields,
)
from synesis_coder.llm_client import LLMClient
from synesis_coder.llm_client import _parse_json_response as parse_json_response
from synesis_coder.modes.abstract_mode import process_abstract
from synesis_coder.modes.dataset_mode import process_dataset
from synesis_coder.modes.document_mode import process_document, read_document
from synesis_coder.modes.item_mode import NoAnnotation, process_item
from synesis_coder.modes.ontology_mode import process_ontology
from synesis_coder.ontology_publish import InputsChanged
from synesis_coder.run_state import list_runs, read_run
from synesis_coder.run_state import status as run_status
from synesis_coder.template_lint import altered_guideline_lines
from synesis_coder.text_cleaner import clean_document
from synesis_coder.token_usage import TokenUsage

API_VERSION = "1"

from synesis_coder.json_schemas import SCHEMA_NAMES  # noqa: E402,F401
from synesis_coder.json_schemas import schema as get_schema  # noqa: E402,F401
from synesis_coder.queue_client import PendingRequest, QueueClient  # noqa: E402,F401


class project_env:
    """Contexto: aplica o `.env` do projeto e, ao sair, devolve `os.environ` ao estado anterior.

    `load_project_env` altera o ambiente do processo e não desfaz: num processo que atende
    vários projetos (servidor, orquestrador), o modelo, a chave e o idioma de um projeto
    contaminavam o seguinte (achado 3 da revisão de 2026-12-09). Use::

        with api.project_env(projeto):
            api.process_abstract(projeto, ...)
    """

    def __init__(self, project_path, override: bool = False):
        self.project_path = project_path
        self.override = override
        self.loaded: Optional[Path] = None
        self._saved: dict = {}

    def __enter__(self) -> "project_env":
        import os

        self._saved = dict(os.environ)
        self.loaded = load_project_env(self.project_path, override=self.override)
        return self

    def __exit__(self, *exc: Any) -> None:
        import os

        os.environ.clear()
        os.environ.update(self._saved)


def load_project_env(project_path, override: bool = False) -> Optional[Path]:
    """Carrega o `.env` do projeto, como a linha de comando faz. Chamar ANTES dos modos.

    A CLI carrega o `.env` da pasta onde o comando roda ao ser importada; quem usa esta
    API não passa por ela, e sem esta chamada o modelo, o idioma e a conexão do projeto
    não valeriam. Procura `.env` na pasta do `.synp` e nas pastas acima (como o
    python-dotenv faz a partir da pasta atual), e depois o arquivo de padrões de
    `SYNESIS_CODER_ENV_FILE`, se declarado. Com `override=False` (padrão), variáveis já
    definidas no ambiente vencem: é a mesma precedência da CLI.

    Returns:
        O `.env` do projeto carregado, ou None se não houver.
    """
    import os

    from dotenv import load_dotenv

    found: Optional[Path] = None
    folder = Path(project_path).resolve().parent
    for candidate in (folder, *folder.parents):
        if (candidate / ".env").is_file():
            found = candidate / ".env"
            break
    if found is not None:
        load_dotenv(found, override=override)
    defaults = os.environ.get("SYNESIS_CODER_ENV_FILE", "").strip()
    if defaults:
        load_dotenv(defaults, override=override)
    return found

# Mensagens da correção em texto livre: as mesmas que o caminho por API envia.
build_fix_messages = LLMClient._build_fix_messages

MODES = {
    "abstract": process_abstract,
    "dataset": process_dataset,
    "document": process_document,
    "ontology": process_ontology,
    "item": process_item,
}


class InjectedClient(Protocol):
    """O que um cliente injetado (`client=`) precisa oferecer aos modos.

    É o contrato que a `synesis-skill` implementa no handoff. Os métodos de correção
    recebem `generation_messages` (0.16.0) e devem aceitar argumentos nomeados novos
    (`**kwargs`): o coder só os envia quando os tem, mas um cliente com assinatura fixa
    quebraria na primeira versão que acrescentasse um.
    """

    model: Any
    recorder: Any
    usage: Any

    def supports_json_schema(self) -> bool: ...

    def thinking_label(self, want_thinking: bool = False) -> str: ...

    def call(self, messages: List[dict], temperature: Optional[float] = None,
             max_tokens: int = 0, thinking: bool = True,
             thinking_budget: Optional[int] = None) -> str: ...

    async def call_async(self, messages: List[dict], temperature: Optional[float] = None,
                         max_tokens: int = 0, thinking: bool = True,
                         thinking_budget: Optional[int] = None,
                         context: Optional[tuple] = None) -> str: ...

    def call_json(self, messages: List[dict], schema: dict, temperature: Optional[float] = None,
                  max_tokens: int = 0, correction: bool = False) -> Optional[dict]: ...

    async def call_json_async(self, messages: List[dict], schema: dict,
                              temperature: Optional[float] = None, max_tokens: int = 0,
                              context: Optional[tuple] = None,
                              correction: bool = False) -> Optional[dict]: ...

    def fix(self, previous_output: str, errors: str, temperature: float = 0.2,
            max_tokens: int = 0, system: Optional[str] = None, schema: Optional[dict] = None,
            **kwargs: Any) -> str: ...

    async def fix_async(self, previous_output: str, errors: str, temperature: float = 0.2,
                        max_tokens: int = 0, context: Optional[tuple] = None,
                        system: Optional[str] = None, schema: Optional[dict] = None,
                        **kwargs: Any) -> str: ...


__all__ = [
    "API_VERSION", "MODES", "InjectedClient", "load_project_env",
    "process_abstract", "process_dataset", "process_document", "process_ontology", "process_item",
    "build_fix_messages", "parse_json_response",
    "read_document", "clean_document", "extract_abstract_from_bib", "locate_excerpt",
    "quotation_fields", "item_quotation",
    "run_status", "read_run", "list_runs",
    "TokenUsage", "altered_guideline_lines", "InputsChanged", "NoAnnotation", "LLMClient",
]
