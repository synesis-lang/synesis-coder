"""Relatório por tarefa de uma execução em lote (A8, 0.16.0).

Cada execução de `abstract`, `dataset`, `document`, `critique` e `refine` grava em
`<projeto>.runs/<execução>/`:

- `units.jsonl`: uma linha de cabeçalho (`"type": "run"`, com as tarefas esperadas) e
  uma linha por tarefa concluída (`"type": "task"`), escrita assim que a tarefa termina;
- `summary.json`: o resumo, ao fim. As contagens são recalculáveis a partir de `units.jsonl`;
  `usage`, `budget` e `finished` existem só no `summary.json` (o `status` os acrescenta).

O relatório **registra**; não decide nem retoma nada. O `.syn` gravado continua sendo o
resultado, e a retomada continua a de cada modo (`--resume`, manifesto). A pasta só
recebe `.jsonl` e `.json`, que o compilador não lê: um INCLUDE amplo (o compilador lê
pastas recursivamente) não compila nada daqui.

Estados por dimensão (`structure`, `anchoring`, `interpretation`, `coverage`):
`accepted`, `rejected`, `inconclusive`, `not_evaluated`, `not_applicable`. Uma tarefa
esperada sem linha aparece como `not_evaluated` no `status`, nunca como aceita.

`SYNESIS_CODER_REPORT=0` desliga o relatório (a suíte de testes o desliga).

**Progresso para agentes** (ponto 5 do Estudo_Coder_Nativo_para_Agentes): `units.jsonl` é o
fluxo de progresso. Cada linha é gravada e descarregada (`flush`) assim que a tarefa termina;
ler o arquivo durante a execução é seguro (`read_run` ignora uma última linha incompleta). A
pasta é anunciada no início (log `Run report: …` e `CURRENT_RUN_DIR`), e `status` informa
`in_progress` enquanto o `summary.json` não existe. Sem protocolo de eventos: o arquivo é a
única fonte da verdade. Formato das linhas: esquema `unit` (`json_schemas.py`).
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_VERSION = 1
REPORT_ENV = "SYNESIS_CODER_REPORT"
# Pasta onde gravar os relatórios, no lugar de `<projeto>.runs/` (`--report-dir`, A10):
# um agente pode pôr o relatório dentro do registro da própria execução.
REPORT_DIR_ENV = "SYNESIS_CODER_REPORT_DIR"
UNITS = "units.jsonl"

logger = logging.getLogger(__name__)

# Pasta do relatório da execução em andamento neste processo (None fora de uma execução).
CURRENT_RUN_DIR: Optional[Path] = None
SUMMARY = "summary.json"
DIMENSIONS = ("structure", "anchoring", "interpretation", "coverage")

# Resumo da última execução terminada neste processo (ver RunReport.finish).
LAST_SUMMARY: Optional[Dict[str, Any]] = None
STATES = ("accepted", "rejected", "inconclusive", "not_evaluated", "not_applicable")


def runs_dir(project_path: Path) -> Path:
    """Pasta dos relatórios de um projeto: `<pasta do .synp>/<nome>.runs/`."""
    project_path = Path(project_path).resolve()
    return project_path.parent / f"{project_path.stem}.runs"


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _coder_version() -> str:
    try:
        from importlib.metadata import version

        return version("synesis-coder")
    except Exception:  # pragma: no cover - instalação sem metadados
        return "unknown"


class RunReport:
    """Grava o relatório de uma execução. Sem pasta (desligado), todas as chamadas são inócuas."""

    def __init__(self, run_dir: Optional[Path], header: Dict[str, Any]):
        self.run_dir = run_dir
        self.header = header
        self._records: List[Dict[str, Any]] = []

    @classmethod
    def start(
        cls,
        project_path: Path,
        mode: str,
        expected: Iterable[str],
        *,
        model: Optional[str] = None,
        report_dir: Optional[Path] = None,
    ) -> "RunReport":
        from synesis_coder import budget

        budget.start_run()  # o teto de tokens/custo conta a partir daqui
        started = _dt.datetime.now(_dt.timezone.utc)
        run_id = f"{started:%Y%m%dT%H%M%S%fZ}-{mode}"
        header = {
            "type": "run",
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "mode": mode,
            "project": str(Path(project_path).resolve()),
            "started": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "coder_version": _coder_version(),
            "model": model if isinstance(model, str) else None,
            "expected": list(expected),
        }
        if os.environ.get(REPORT_ENV, "1").strip() == "0":
            return cls(None, header)
        env_dir = os.environ.get(REPORT_DIR_ENV, "").strip()
        base = Path(report_dir) if report_dir else (Path(env_dir) if env_dir else runs_dir(project_path))
        run_dir = base / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        report = cls(run_dir, header)
        report._append(header)
        global CURRENT_RUN_DIR
        CURRENT_RUN_DIR = run_dir
        logger.info("Run report: %s (progress: %s)", run_dir, UNITS)
        return report

    @property
    def enabled(self) -> bool:
        return self.run_dir is not None

    def _append(self, obj: Dict[str, Any]) -> None:
        if self.run_dir is None:
            return
        with open(self.run_dir / UNITS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
            fh.flush()

    def record(
        self,
        task: str,
        *,
        execution: str = "completed",
        structure: Optional[str] = None,
        anchoring: Optional[str] = None,
        interpretation: Optional[str] = None,
        coverage: Optional[str] = None,
        judged_by: Optional[Dict[str, str]] = None,
        absence: Optional[str] = None,
        output: Optional[Path] = None,
        items: Optional[int] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Registra uma tarefa. Dimensão não informada = `not_evaluated`.

        A fila é derivada: `pending` quando a execução falhou ou alguma dimensão ficou
        rejeitada ou inconclusiva; `none` caso contrário. Ausência declarada não é
        pendência: é uma conclusão.
        """
        evaluation = {
            "structure": structure or "not_evaluated",
            "anchoring": anchoring or "not_evaluated",
            "interpretation": interpretation or "not_evaluated",
            "coverage": coverage or "not_evaluated",
        }
        pending = execution != "completed" or any(
            v in ("rejected", "inconclusive") for v in evaluation.values()
        )
        rec = {
            "type": "task",
            "task": task,
            "execution": execution,
            "evaluation": evaluation,
            "judged_by": judged_by or {},
            "absence": absence,
            "queue": "pending" if pending else "none",
            "output": str(output) if output is not None else None,
            "items": items,
            "note": note,
            "at": _now(),
        }
        self._records.append(rec)
        self._append(rec)
        return rec

    def finish(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Grava `summary.json` e devolve o resumo.

        `extra` acrescenta chaves ao resumo (ex.: `usage` com os tokens do gerador e do
        crítico do `--verify`); não substitui as chaves derivadas das tarefas.

        O resumo também fica em `LAST_SUMMARY` (um comando por processo): a linha de
        comando o lê para escolher o código de saída (A9), mesmo com o relatório
        desligado.
        """
        global LAST_SUMMARY, CURRENT_RUN_DIR
        CURRENT_RUN_DIR = None
        summary = summarize(self.header, self._records)
        for k, v in (extra or {}).items():
            summary.setdefault(k, v)
        from synesis_coder import budget

        budget_state = budget.state()
        if budget_state is not None:
            summary.setdefault("budget", budget_state)
        summary["run_dir"] = str(self.run_dir) if self.run_dir is not None else None
        LAST_SUMMARY = summary
        if self.run_dir is not None:
            summary["finished"] = _now()
            (self.run_dir / SUMMARY).write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        return summary


def summarize(header: Dict[str, Any], records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Resumo derivado das linhas: contagens, pendências e tarefas sem linha."""
    last: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        last[rec["task"]] = rec  # o último evento de cada tarefa vale
    expected = list(header.get("expected") or [])
    not_recorded = [t for t in expected if t not in last]
    evaluation = {d: dict(Counter(r["evaluation"].get(d, "not_evaluated") for r in last.values()))
                  for d in DIMENSIONS}
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": header.get("run_id"),
        "mode": header.get("mode"),
        "project": header.get("project"),
        "started": header.get("started"),
        "tasks_expected": len(expected),
        "tasks_recorded": len(last),
        "not_recorded": not_recorded,
        "execution": dict(Counter(r["execution"] for r in last.values())),
        "evaluation": evaluation,
        "absences": sum(1 for r in last.values() if r.get("absence")),
        "pending": sorted(t for t, r in last.items() if r["queue"] == "pending"),
        # Incompletas: a execução falhou ou alguma dimensão ficou inconclusiva. Uma
        # crítica que REJEITA (sugere revisão) é pendência de leitura, não tarefa
        # incompleta: não muda o código de saída.
        "incomplete": sorted(
            t for t, r in last.items()
            if r["execution"] != "completed" or "inconclusive" in r["evaluation"].values()
        ),
    }


def read_run(run_dir: Path) -> Dict[str, Any]:
    """Lê `units.jsonl` tolerando uma última linha incompleta (execução interrompida)."""
    header: Dict[str, Any] = {}
    records: List[Dict[str, Any]] = []
    truncated = False
    lines = (Path(run_dir) / UNITS).read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            if n == len(lines) - 1:
                truncated = True
                continue
            raise
        if obj.get("type") == "run":
            header = obj
        elif obj.get("type") == "task":
            records.append(obj)
    summary = summarize(header, records)
    summary["truncated_tail"] = truncated
    return {"header": header, "records": records, "summary": summary}


def list_runs(project_path: Path) -> List[Path]:
    base = runs_dir(project_path)
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if (p / UNITS).is_file())


def status(project_path: Optional[Path] = None, run_id: Optional[str] = None, *,
           run_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Resumo de uma execução (a última, por padrão), sem chamar o modelo.

    `run_dir` lê uma pasta de relatório diretamente (ex.: `--report-dir` da Skill). Pode ser
    chamado durante a execução: `in_progress` fica verdadeiro até existir o `summary.json`.
    Também confere o relatório contra os arquivos: saída registrada que não existe
    mais aparece em `divergences`. Mostra; não corrige.
    """
    if run_dir is not None:
        run_dir = Path(run_dir)
        if not (run_dir / UNITS).exists():
            raise FileNotFoundError(f"No {UNITS} in {run_dir}")
        runs = [run_dir]
    else:
        if project_path is None:
            raise ValueError("give project_path or run_dir")
        runs = list_runs(project_path)
        if not runs:
            raise FileNotFoundError(f"No run report found in {runs_dir(project_path)}")
        if run_id:
            chosen = [p for p in runs if p.name == run_id]
            if not chosen:
                raise FileNotFoundError(f"Run {run_id!r} not found in {runs_dir(project_path)}")
            run_dir = chosen[0]
        else:
            run_dir = runs[-1]
    data = read_run(run_dir)
    last: Dict[str, Dict[str, Any]] = {}
    for rec in data["records"]:
        last[rec["task"]] = rec
    divergences = sorted(
        {r["output"] for r in last.values() if r.get("output") and not Path(r["output"]).exists()}
    )
    summary: Dict[str, Any] = data["summary"]
    summary["run_dir"] = str(run_dir)
    summary["divergences"] = divergences
    summary["runs_available"] = [p.name for p in runs]
    final = run_dir / SUMMARY
    summary["in_progress"] = not final.exists()
    if final.exists():
        # Campos que não vêm das linhas (usage, budget, finished, error): do resumo final.
        try:
            for k, v in json.loads(final.read_text(encoding="utf-8")).items():
                summary.setdefault(k, v)
        except (OSError, ValueError):
            pass
    return summary


def summary_line(summary: Dict[str, Any]) -> str:
    """Uma linha para o terminal: aceitas, ausências, pendências, falhas."""
    ex = summary.get("execution", {})
    structure = summary.get("evaluation", {}).get("structure", {})
    return (
        f"Report: {summary.get('tasks_recorded', 0)}/{summary.get('tasks_expected', 0)} task(s) | "
        f"accepted {structure.get('accepted', 0)} | absences {summary.get('absences', 0)} | "
        f"pending {len(summary.get('pending', []))} | failed {ex.get('failed', 0)}"
    )
