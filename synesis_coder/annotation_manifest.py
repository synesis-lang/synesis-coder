"""annotation_manifest.py - Manifesto e retomada de uma PHASE ANNOTATIONS de enriquecimento.

SEP-0003 §5.2, item 5 (estado da execução). O manifesto de `manifest.py` descreve UM
destino `.syno`; uma fase de anotação grava em vários `.syn`, e a unidade é o ITEM. Este
é o equivalente por unidade, e usa dele os utilitários (gravação atômica, hashes, remoção
de segredos). Unificar os dois numa moldura parametrizada por unidade é o P7 da SEP-0002.

O que ele garante:

- **Ponto de retomada.** Cada proposta que passa pela barreira é registrada assim que chega
  (em lotes pequenos e ao sair, mesmo por exceção ou Ctrl-C). Uma execução interrompida
  não perde as chamadas ao modelo já feitas.
- **Reuso sem chamar o modelo.** Na execução seguinte, uma proposta guardada com a MESMA
  entrada e a MESMA configuração é reaproveitada; ela passa de novo pela barreira contra o
  arquivo atual, então o reuso nunca contorna a validação.
- **Rejeição lembrada.** Uma unidade rejeitada com a mesma entrada e a mesma configuração
  não é consultada de novo, salvo `--retry-rejected`.
- **Conflito sem perda.** Se um arquivo mudou durante a execução, as suas propostas ficam
  guardadas e a nova execução as reaproveita sobre o arquivo atual.

A unidade é identificada por `<bibref>#<impressão digital da citação>`: o localizador da
SEP, já único (uma impressão repetida é recusada antes de chegar aqui).

O manifesto fica ao lado do `.synp`: `<projeto>.<fase>.manifest.json`. Não guarda segredos.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from synesis_coder import manifest as mf

MANIFEST_VERSION = 1
KIND = "annotation-enrichment"

# Estado da execução (campo `status`)
RUNNING = "running"
COMPLETED = "completed"
INTERRUPTED = "interrupted"

# Estado de uma unidade
PROPOSED = "proposed"  # passou pela barreira, ainda não gravada
APPLIED = "applied"  # gravada no arquivo
REJECTED = "rejected"  # recusada pela barreira, ou o modelo não respondeu

# Quantas propostas novas entre duas gravações do manifesto. Gravar a cada unidade custaria
# reescrever o arquivo inteiro n vezes; 5 perde no máximo 5 chamadas numa queda.
CHECKPOINT_EVERY = 5

FieldChunk = Tuple[str, List[str]]


def unit_key(bibref: str, fingerprint: str) -> str:
    return f"{bibref}#{fingerprint}"


def unit_hash(inputs: Dict[str, List[str]], missing: List[str], source: str) -> str:
    """Tudo o que entra no prompt de uma unidade: se mudar, a proposta guardada não vale."""
    payload = json.dumps(
        {"inputs": inputs, "missing": list(missing), "source": source},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def config_hash(text: str) -> str:
    return mf.sha_text(text)[:16]


@dataclass
class AnnotationManifest:
    """Estado de uma fase de enriquecimento: uma entrada por unidade."""

    path: Optional[Path]  # None = sem persistência (dry-run, ou uso direto em teste)
    phase: str
    status: str = ""
    started_at: str = ""
    finished_at: str = ""
    config: Dict[str, Any] = field(default_factory=dict)
    units: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    stale: int = 0  # propostas descartadas porque a configuração mudou
    _unsaved: int = field(default=0, repr=False)

    # ------------------------------------------------------------ disco

    @classmethod
    def load(cls, path: Optional[Path], phase: str) -> "AnnotationManifest":
        if path is None or not Path(path).is_file():
            return cls(path=path, phase=phase)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            path=Path(path), phase=data.get("phase", phase), status=data.get("status", ""),
            started_at=data.get("started_at", ""), finished_at=data.get("finished_at", ""),
            config=data.get("config", {}), units=data.get("units", {}),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "manifest_version": MANIFEST_VERSION,
            "kind": KIND,
            "phase": self.phase,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "config": mf.without_secrets(self.config),
            "units": dict(sorted(self.units.items())),
        }

    def save(self) -> None:
        self._unsaved = 0
        if self.path is None:
            return
        mf._atomic_write(self.path, json.dumps(self.to_dict(), ensure_ascii=False, indent=1) + "\n")

    # ------------------------------------------------------------ execução

    @property
    def was_interrupted(self) -> bool:
        """A execução anterior não terminou (caiu, ou foi interrompida)."""
        return self.status in (RUNNING, INTERRUPTED)

    def begin(self, config: Dict[str, Any]) -> None:
        """Abre uma execução. Propostas feitas com outra configuração deixam de valer."""
        clean = mf.without_secrets(config)
        if self.units and self.config != clean:
            self.stale = sum(1 for r in self.units.values() if r.get("state") in (PROPOSED, REJECTED))
            self.units = {k: r for k, r in self.units.items() if r.get("state") == APPLIED}
        self.config = clean
        self.status = RUNNING
        self.started_at, self.finished_at = mf.now(), ""
        self.save()

    def reusable(self, key: str, input_hash: str) -> Optional[Dict[str, Any]]:
        """O registro guardado da unidade, se foi feito com esta mesma entrada."""
        record = self.units.get(key)
        if record and record.get("input_hash") == input_hash and record.get("state") in (PROPOSED, REJECTED):
            return record
        return None

    def record(self, key: str, state: str, input_hash: str, *, fields: Optional[List[FieldChunk]] = None,
               reason: str = "", clear: Optional[List[str]] = None) -> None:
        entry: Dict[str, Any] = {"state": state, "input_hash": input_hash, "run": self.started_at}
        if fields is not None:
            entry["fields"] = [[name, list(lines)] for name, lines in fields]
        if clear:
            entry["clear"] = list(clear)  # campos cujo valor antigo sai (--overwrite com resposta null)
        if reason:
            entry["reason"] = reason[:500]
        self.units[key] = entry
        self._unsaved += 1
        if self._unsaved >= CHECKPOINT_EVERY:
            self.save()

    def mark(self, keys: List[str], state: str) -> None:
        for key in keys:
            if key in self.units:
                self.units[key]["state"] = state
                if state == APPLIED:
                    self.units[key].pop("fields", None)  # já está no arquivo; não guarda duas cópias
                    self.units[key].pop("clear", None)
        self._unsaved += len(keys)

    def finish(self, status: str) -> None:
        self.status = status
        self.finished_at = mf.now()
        self.save()

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for record in self.units.values():
            out[record.get("state", "")] = out.get(record.get("state", ""), 0) + 1
        return out


def fields_of(record: Dict[str, Any]) -> List[FieldChunk]:
    """As linhas de campo guardadas numa proposta, na forma que o `merge_fields` recebe."""
    return [(name, list(lines)) for name, lines in record.get("fields", [])]
