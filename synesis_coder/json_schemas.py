"""Esquemas JSON publicados das saídas para agentes (JSON Schema 2020-12).

Os arquivos ficam em `synesis_coder/schemas/` e vão no pacote:

- `unit`: uma linha de `units.jsonl` (cabeçalho `run` ou registro `task`);
- `summary`: o `summary.json` (e o `status --json`);
- `error`: o erro estruturado (`errors.CoderError.to_dict()`);
- `json-output`: o arquivo gravado por `--json` nos comandos em lote (resumo ou erro).

Uso: `synesis-coder schema summary` ou `synesis_coder.api.get_schema("summary")`. Mudança
incompatível num formato sobe `run_state.SCHEMA_VERSION` e o `const` do esquema.
"""

from __future__ import annotations

import json
from importlib import resources
from typing import Any, Dict, Tuple

SCHEMA_NAMES: Tuple[str, ...] = ("unit", "summary", "error", "json-output")


def schema(name: str) -> Dict[str, Any]:
    """O esquema publicado `name` (ver `SCHEMA_NAMES`)."""
    if name not in SCHEMA_NAMES:
        raise ValueError(f"unknown schema {name!r}; available: {', '.join(SCHEMA_NAMES)}")
    text = resources.files("synesis_coder").joinpath("schemas").joinpath(f"{name}.schema.json").read_text(encoding="utf-8")
    data: Dict[str, Any] = json.loads(text)
    return data


def all_schemas() -> Dict[str, Dict[str, Any]]:
    """{nome: esquema} de todos os esquemas, para resolver `$ref` entre eles."""
    return {name: schema(name) for name in SCHEMA_NAMES}
