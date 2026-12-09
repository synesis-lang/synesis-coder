"""Erros estruturados do synesis-coder (ponto 3 do Estudo_Coder_Nativo_para_Agentes).

Um agente não deve precisar interpretar texto para saber o que deu errado. Todo erro que
encerra um comando tem um código próprio do coder (prefixo `C`, distinto dos diagnósticos
E/W/I do compilador), uma mensagem, uma dica e o código de saída. Com `--json`, os comandos
em lote gravam esse objeto no arquivo do resumo (esquema `error`, ver `json_schemas.py`); a
mensagem no stderr e o código de saída continuam os mesmos de antes.

`CoderError` é a base. Exceções já existentes passam a herdar dela sem perder a classe
original (`InputsChanged` continua sendo `RuntimeError`), então quem já as captura não muda.
Exceções que não são `CoderError` são classificadas por tipo em `classify`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# código -> (dica, código de saída)
CODES: Dict[str, tuple] = {
    "C001": ("Unexpected error. Rerun with -v and report the message if it persists.", 1),
    "C002": ("A file or folder was not found. Check the path given on the command line.", 1),
    "C003": ("Invalid input or configuration. Read the message: it names what to change.", 1),
    "C004": ("The operation could not be completed. Read the message; rerun with -v for details.", 1),
    "C005": ("A credential or connection setting is missing. Set it in the project .env "
             "(never on the command line).", 1),
    "C010": ("The inputs changed while the command ran. Rerun on the current state of the project.", 4),
    "C011": ("The destination was changed by someone else. Read it, then rerun.", 4),
    "C020": ("The project could not be loaded. Check the .synp, the template and the INCLUDE paths.", 1),
    "C021": ("The model returned no annotation and gave no reason (inconclusive). Rerun, or try "
             "another model.", 1),
    "C030": ("There is no source text to work on. Give the source or a bibliography with abstracts.", 1),
    "C040": ("The token or cost budget of this run was reached. Raise --budget-tokens/--budget-cost or "
             "resume the remaining tasks later (--resume).", 3),
    "C075": ("A path in the .synp points outside the project folder. Move the file inside it; only "
             "an ontology may come from outside, with INCLUDE SHARED ONTOLOGY.", 1),
}


class CoderError(Exception):
    """Erro do coder com código, dica e código de saída."""

    code = "C001"

    def __init__(self, message: str = "", *, code: Optional[str] = None, hint: Optional[str] = None,
                 details: Optional[Dict[str, Any]] = None, exit_code: Optional[int] = None):
        super().__init__(message)
        if code is not None:
            self.code = code
        self.message = message
        self.hint = hint if hint is not None else CODES.get(self.code, CODES["C001"])[0]
        self.details = details or {}
        self.exit_code = exit_code if exit_code is not None else CODES.get(self.code, CODES["C001"])[1]

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"code": self.code, "message": self.message, "hint": self.hint,
                               "exit_code": self.exit_code}
        if self.details:
            out["details"] = self.details
        return out


class ProjectPathError(CoderError, ValueError):
    """INCLUDE ou TEMPLATE fora da pasta do projeto (regra E075 do compilador)."""

    code = "C075"


class ProjectLoadError(CoderError, ValueError):
    """O projeto não pôde ser lido como o compilador o lê (INCLUDE ausente, .bib ausente...)."""

    code = "C020"


class BudgetExceeded(CoderError, RuntimeError):
    """O teto de tokens ou de custo da execução foi atingido (ponto 4)."""

    code = "C040"


def classify(exc: BaseException, *, unexpected: bool = False) -> Dict[str, Any]:
    """Objeto de erro (esquema `error`) para qualquer exceção."""
    if isinstance(exc, CoderError):
        return exc.to_dict()
    if unexpected:
        code = "C001"
    elif isinstance(exc, FileNotFoundError):
        code = "C002"
    elif isinstance(exc, EnvironmentError):  # OSError: credencial/conexão (ex.: chave ausente)
        code = "C005"
    elif isinstance(exc, ValueError):
        code = "C003"
    elif isinstance(exc, RuntimeError):
        code = "C004"
    else:
        code = "C001"
    hint, exit_code = CODES[code]
    return {"code": code, "message": str(exc), "hint": hint, "exit_code": exit_code}


def make(code: str, message: str, **details: Any) -> Dict[str, Any]:
    """Objeto de erro para uma falha sem exceção (ex.: validação de argumentos)."""
    hint, exit_code = CODES.get(code, CODES["C001"])
    out: Dict[str, Any] = {"code": code, "message": message, "hint": hint, "exit_code": exit_code}
    if details:
        out["details"] = details
    return out
