"""Nomes de arquivo de saída derivados de chaves externas (bibref, id de registro).

Uma chave bibliográfica vem de um `.bib` que o coder não controla. Usada direto como nome
de arquivo, uma chave como `../projeto/anotacao` escapava da pasta de saída e sobrescrevia
arquivos do projeto, inclusive com o bloco de falha de uma anotação rejeitada (revisão de
2026-12-09, achado 1). Aqui:

- `safe_stem` troca só o que é perigoso num nome de arquivo (separadores de caminho, `:`,
  caracteres proibidos no Windows, controles) e tira pontos iniciais; chaves comuns, inclusive
  com acentos, ficam iguais, então a retomada por nome de arquivo continua valendo;
- `file_in` confere o destino final resolvido: o arquivo tem de ficar DIRETAMENTE na pasta
  indicada, ou o coder recusa (C003) em vez de escrever.

Unicidade (2ª revisão de 2026-12-09): trocar caracteres não é injetivo (`a:b` e `a_b` davam o
mesmo `a_b.syn`, e a falha de um apagava a anotação do outro). Quando a troca altera a chave, o
nome ganha `~` + 8 caracteres do sha1 da chave original: `a:b` vira `a_b~<hash>`; chaves que já
eram seguras não mudam. `owned_by_other` ainda recusa sobrescrever um arquivo cujo SOURCE é de
outra chave (defesa contra colisão com arquivos de execuções anteriores).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

from synesis_coder.errors import CoderError

_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_stem(key: str) -> str:
    """Nome de arquivo (sem extensão) seguro e único para a chave; igual à chave quando ela já é segura."""
    original = str(key).lstrip("@").strip()
    stem = _UNSAFE.sub("_", original).lstrip(". ")
    if not stem:
        stem = "_"
    if stem.split(".")[0].upper() in _RESERVED:
        stem = "_" + stem
    if stem != original:
        stem += "~" + hashlib.sha1(original.encode("utf-8")).hexdigest()[:8]
    return stem


def file_in(directory: Path, filename: str) -> Path:
    """`directory/filename`, garantido dentro de `directory` (resolvido); senão, C003."""
    base = Path(directory).resolve()
    target = (base / filename).resolve()
    if target.parent != base:
        raise CoderError(f"output file {target} would be written outside the output folder {base}",
                         code="C003")
    return Path(directory) / filename


_SOURCE_KEY = re.compile(r"^SOURCE\s+@(\S+)", re.M)


def owned_by_other(path: Path, key: str) -> Optional[str]:
    """A chave do SOURCE de `path`, quando o arquivo existe e pertence a OUTRA chave; senão None."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    m = _SOURCE_KEY.search(text)
    owner = m.group(1) if m else None
    return owner if owner is not None and owner != str(key).lstrip("@").strip() else None


def per_key_path(directory: Path, key: str, suffix: str = ".syn") -> Path:
    """Arquivo de saída de uma chave (um por referência ou por registro)."""
    return file_in(directory, safe_stem(key) + suffix)
