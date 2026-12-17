"""Consolidate the finished and screened batches in a Craft Essence series."""

import csv
import json
from pathlib import Path
from typing import Any


def write_series(directory: Path, plan: dict[str, Any]) -> None:
    rows: list[dict[str, Any]] = []
    batches = []
    completed = set(plan["completed"])
    for batch in plan["batches"]:
        name = batch["name"]
        report = directory / name / "metricas.json"
        if not report.is_file():
            if name in completed:
                raise RuntimeError(f"Falta el informe de {name}. Recupéralo antes de continuar.")
            continue
        metrics = json.loads(report.read_text(encoding="utf-8"))
        actual = [row["catalog_id"] for row in metrics["rows"]]
        expected = [row["catalog_id"] for row in batch["selection"]]
        if actual != expected:
            raise RuntimeError(f"Las métricas de {name} no corresponden a la selección guardada.")
        rows.extend({"lote": name, **row} for row in metrics["rows"])
        batches.append((name, len(actual), metrics["summary"], name in completed))

    fields = list(rows[0]) if rows else ["lote", "catalog_id", "name", "total_qwen_tokens"]
    temporary = directory / "metricas-por-fondo.tmp"
    with temporary.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(directory / "metricas-por-fondo.csv")

    planned = sum(len(batch["selection"]) for batch in plan["batches"])
    finished = sum(len(batch["selection"]) for batch in plan["batches"] if batch["name"] in completed)
    tokens = sum(row["total_qwen_tokens"] for row in rows)
    analyzed = sum(row["all_qwen_calls_s"] for row in rows)
    generated = sum(row["all_successful_comfy_s"] for row in rows)
    stored = sum(row["all_recorded_sync_s"] for row in rows)
    screened = sum(row["scene_check_seconds"] for row in rows)
    missing = sum(
        summary["tokens"]["calls_without_full_counts"] + summary["scene_check"]["calls_without_full_counts"]
        for _, _, summary, _ in batches
    )
    lines = [
        f"# Craft Essences · {plan['name']}",
        "",
        f"**{finished} de {planned} fondos** pasaron el control visual local. "
        "La aprobación editorial se hace en Art Studio.",
        "",
        f"El CSV contiene {len(rows)} fondos medidos y {tokens:,} tokens de Qwen contabilizados. "
        f"Hubo {missing} llamadas con algún contador ausente.",
        "",
        "| Etapa | Segundos acumulados |",
        "| --- | ---: |",
        f"| Llamadas de Qwen para redactar briefs | {analyzed:.2f} |",
        f"| Ejecuciones exitosas de ComfyUI | {generated:.2f} |",
        f"| Sincronización registrada con R2 | {stored:.2f} |",
        f"| Llamadas de Qwen para inspección | {screened:.2f} |",
        "",
        "Los segundos se suman por etapa y pueden incluir reintentos. El informe de cada lote incluye su tiempo "
        "transcurrido y los contadores de entrada y salida.",
        "",
        "[CSV consolidado por fondo](metricas-por-fondo.csv)",
        "",
        "| Lote | Fondos medidos | Estado del control |",
        "| --- | ---: | --- |",
    ]
    for name, count, _, done in batches:
        status = "Completo" if done else "Revisión pendiente"
        lines.append(f"| [{name}]({name}/informe.md) | {count} | {status} |")
    temporary = directory / "informe.tmp"
    temporary.write_text("\n".join([*lines, ""]), encoding="utf-8")
    temporary.replace(directory / "informe.md")
