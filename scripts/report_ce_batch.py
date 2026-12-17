"""Audit a completed Craft Essence batch and export per-entry timing and usage."""

import argparse
import csv
import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from statistics import mean
from typing import Any

import httpx
from PIL import Image, ImageDraw
from sqlalchemy import select

from art_studio.application.ce_profile import seal_text_graph, verify_execution
from art_studio.config import Settings
from art_studio.infrastructure.persistence.db import Database, Media
from art_studio.infrastructure.storage.providers import S3CompatibleStorageProvider

API = "/api/v1/studio/craft-essences"


def execution_seconds(history: dict[str, Any]) -> float:
    times = {name: data["timestamp"] for name, data in history["status"]["messages"]}
    return (times["execution_success"] - times["execution_start"]) / 1000


def saved_history(comfy: httpx.Client, prompt: str) -> dict[str, Any] | None:
    try:
        response = comfy.get(f"/history/{prompt}", timeout=5).raise_for_status()
    except (httpx.RequestError, httpx.HTTPStatusError):
        return None
    return response.json().get(prompt)


def completed_row(
    entry: dict[str, Any],
    usage: list[dict[str, Any]],
    studio: httpx.Client,
    comfy: httpx.Client,
) -> tuple[dict[str, Any], bytes]:
    detail = studio.get(f"{API}/entries/{entry['id']}").raise_for_status().json()
    attempt = detail["attempts"][0]
    job = studio.get(f"/api/v1/studio/jobs/{attempt['job']['id']}").raise_for_status().json()
    if not attempt["storage"]["verified"] or not all(item["remote_verified"] for item in attempt["media"]):
        raise SystemExit(f"Slot {entry['slot']} has media without a verified remote copy")
    provider = saved_history(comfy, job["external_id"])
    record = job["request"]["craft_essence"]
    if provider:
        graph_hash = verify_execution(job["snapshot"], record, provider)
        comfy_seconds = execution_seconds(provider)
        timing_source = "provider"
    else:
        graph_hash = seal_text_graph(job["snapshot"])
        if job["state"] != "succeeded" or graph_hash != record["graph_sha256"]:
            raise SystemExit(f"Slot {entry['slot']} has no verified execution record")
        comfy_seconds = job["seconds"] if job["seconds"] is not None else job["submitted_to_finished_seconds"]
        if comfy_seconds is None:
            raise SystemExit(f"Slot {entry['slot']} has no recorded generation timing")
        timing_source = "studio"
    indexed = {item["role"]: item for item in attempt["media"]}
    if set(indexed) != {"master", "web-1536", "web-1080", "web-320"}:
        raise SystemExit(f"Slot {entry['slot']} has incomplete media")
    thumbnail = indexed["web-320"]
    image_data = studio.get(thumbnail["url"]).raise_for_status().content
    if hashlib.sha256(image_data).hexdigest() != thumbnail["sha256"]:
        raise SystemExit(f"Slot {entry['slot']} has a thumbnail integrity mismatch")
    sources = entry["catalog"]
    provenance = detail["brief"]["provenance"]
    if not usage or not any(call["status"] == "validated" for call in usage):
        raise SystemExit(f"Slot {entry['slot']} has no validated Qwen usage")
    analysis_seconds = provenance["analysis_stage_seconds"]
    sync_seconds = attempt["storage"]["seconds"]
    verified_at = attempt["storage"].get("verified_at")
    if verified_at:
        ready_at = datetime.fromisoformat(verified_at)
        ready_source = "verified_at"
    elif entry["stage"] == "review":
        ready_at = datetime.fromisoformat(entry["updated_at"])
        ready_source = "review_entered"
    else:
        ready_at = datetime.fromisoformat(job["finished_at"]) + timedelta(seconds=sync_seconds)
        ready_source = "estimated"
    previous_seconds = 0.0
    previous_sync = 0.0
    for previous in detail["attempts"][1:]:
        if previous["job"] and previous["job"]["state"] == "succeeded":
            prompt = previous["job"]["external_id"]
            observed = saved_history(comfy, prompt)
            if observed:
                previous_seconds += execution_seconds(observed)
            else:
                previous_seconds += previous["job"]["seconds"] or 0
        previous_sync += previous["storage"].get("seconds", 0.0)
    return {
        "slot": entry["slot"],
        "catalog_id": sources["catalog_id"],
        "name": sources["name"],
        "category": sources["category"],
        "review": attempt["review"],
        "seed": job["request"]["seed"],
        "analysis_stage_s": analysis_seconds,
        "all_qwen_calls_s": round(sum(call["seconds"] for call in usage), 3),
        "comfy_s": round(comfy_seconds, 3),
        "comfy_timing_source": timing_source,
        "sync_s": sync_seconds,
        "all_successful_comfy_s": round(comfy_seconds + previous_seconds, 3),
        "all_recorded_sync_s": round(sync_seconds + previous_sync, 3),
        "processing_s": round(analysis_seconds + comfy_seconds + sync_seconds, 3),
        "queue_to_review_s": round(
            (ready_at - datetime.fromisoformat(job["created_at"])).total_seconds(),
            3,
        ),
        "first_qwen_to_review_s": round(
            (ready_at - datetime.fromisoformat(usage[0]["started_at"])).total_seconds(),
            3,
        ),
        "input_tokens": sum(call["input_tokens"] for call in usage if call["input_tokens"] is not None),
        "output_tokens": sum(call["output_tokens"] for call in usage if call["output_tokens"] is not None),
        "qwen_calls": len(usage),
        "qwen_failed_calls": sum(call["status"] != "validated" for call in usage),
        "qwen_calls_without_full_counts": sum(
            call["input_tokens"] is None or call["output_tokens"] is None for call in usage
        ),
        "generation_attempts": len(detail["attempts"]),
        "r2_files": attempt["storage"]["files"],
        "r2_bytes": attempt["storage"]["bytes"],
        "graph_sha256": graph_hash,
        "job_id": job["id"],
        "comfy_id": job["external_id"],
        "revision_id": attempt["revision_id"],
        "ready_at": ready_at.isoformat(),
        "ready_at_source": ready_source,
    }, image_data


def audit_sample(
    outputs: list[dict[str, Any]],
    config: Settings,
) -> list[dict[str, Any]]:
    if not config.s3_bucket or config.storage_provider != "s3":
        raise SystemExit("The existing private S3-compatible storage must be configured")
    db = Database(config.data_dir / "studio.sqlite3")
    remote = S3CompatibleStorageProvider(config, config.s3_bucket)
    evidence = []
    indices = sorted({0, len(outputs) // 2, len(outputs) - 1})
    with db.sessions() as session:
        for index in indices:
            output = outputs[index]
            for item in session.scalars(select(Media).where(Media.revision_id == output["revision_id"])):
                head = remote.client.head_object(Bucket=config.s3_bucket, Key=item.key)
                if (head["ContentType"], head["ContentLength"], head["Metadata"].get("sha256")) != (
                    item.mime,
                    item.bytes,
                    item.sha256,
                ):
                    raise SystemExit(f"R2 metadata mismatch in slot {output['slot']}")
                remote.read(item.key, item.sha256, item.bytes)
                evidence.append(
                    {"slot": output["slot"], "role": item.role, "bytes": item.bytes, "sha256": item.sha256}
                )
    return evidence


def write_report(
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
    directory: Path,
    report: Path,
) -> None:
    def link(file: str) -> str:
        return Path(os.path.relpath(directory / file, report.parent)).as_posix()

    total_secs = summary["batch_seconds"]
    residual = summary["remaining"]
    input_tokens = summary["tokens"]["input"]
    output_tokens = summary["tokens"]["output"]
    missing_counts = summary["tokens"]["calls_without_full_counts"]
    spanish_category = {"event": "evento", "standard": "estándar", "gift": "regalo", "bond": "vínculo"}
    categories = ", ".join(
        f"{count} de {spanish_category.get(kind, kind)}" for kind, count in summary["categories"].items()
    )
    averages = summary["averages_s"]
    minutes, seconds = divmod(round(total_secs), 60)
    lines = [
        f"# Craft Essences · Lote de {len(rows)}",
        "",
        f"**{len(rows)} fondos generados y sincronizados.** "
        f"El lote abarcó {categories}. Quedan {residual} identidades elegibles sin seleccionar.",
        "",
        f"Transcurrieron **{minutes} min {seconds} s** "
        f"desde el inicio del lote hasta su última entrada verificada. "
        f"El intervalo local en Bogotá fue **{summary['started_local']}–{summary['finished_local']}**.",
        "",
        f"Por imagen, el análisis promedió **{averages['analysis_stage_s']:.2f} s**, "
        f"ComfyUI **{averages['comfy_s']:.2f} s** y R2 **{averages['sync_s']:.2f} s**.",
        "",
        "## Tiempo y tokens de Qwen por imagen",
        "",
        "Todos los tiempos están en segundos. Análisis cubre la preparación y el brief final validado. "
        "Qwen acumula la duración de todas las llamadas registradas para esa identidad. ComfyUI mide la ejecución "
        "del grafo. R2 mide la sincronización. Activo suma análisis, ComfyUI y R2 de las etapas completadas. "
        "Desde Qwen incluye la espera entre fases.",
        "",
        "| CE · ID NA | Categoría | Análisis | Qwen | ComfyUI | R2 | Activo | Desde Qwen | Entrada | Salida | Llamadas |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        name = row["name"].replace("|", r"\|")
        lines.append(
            f"| {name} · {row['catalog_id']} | {spanish_category.get(row['category'], row['category'])} "
            f"| {row['analysis_stage_s']:.2f} | {row['all_qwen_calls_s']:.2f} | {row['comfy_s']:.2f} "
            f"| {row['sync_s']:.2f} | {row['processing_s']:.2f} | {row['first_qwen_to_review_s']:.2f} "
            f"| {row['input_tokens']} | {row['output_tokens']} | {row['qwen_calls']} |"
        )
    lines.extend(
        [
            "",
            f"**Qwen3-VL registró {input_tokens:,} tokens de entrada y {output_tokens:,} de salida "
            f"({input_tokens + output_tokens:,} en total)** en {summary['tokens']['calls']} llamadas. "
            f"El total incluye las llamadas sin brief validado ({summary['tokens']['failed_calls']}). "
            f"Hubo {missing_counts} llamadas sin ambos contadores. "
            "Los contadores provienen de Ollama. La inferencia se hizo localmente y no generó un cargo por tokens de API. "
            "ComfyUI se midió en segundos y el consumo de Codex queda fuera de estos datos.",
            "",
            "## Almacenamiento y validación",
            "",
            f"Las {summary['objects']} copias en R2 privado suman {summary['bytes']:,} bytes. "
            f"Se verificaron {len(summary['r2_spot_checks'])} objetos con HEAD y GET autenticado directo como comprobación adicional. "
            "Art Studio verificó el grafo V1 de solo texto antes de guardar cada resultado. "
            "La campaña conserva el perfil panorámico 1536 × 864 y el checkpoint Illustrious XL v2.0. "
            "Los resultados están disponibles en la revisión privada de Studio.",
            "",
            f"[CSV por imagen]({link('metricas-por-imagen.csv')}) · "
            f"[Evidencia JSON]({link('metricas.json')}) · [Galería de fondos]({link('fondos.jpg')}) · "
            "[Campaña local](http://127.0.0.1:8766/#craft-essences)",
            "",
        ]
    )
    scene = summary.get("scene_check")
    if scene:
        lines.extend(
            [
                "## Control visual asistido",
                "",
                "El verificador local examina los fondos terminados en busca de figuras humanas. Sus resultados sirven de "
                "referencia para la revisión editorial. El tiempo del control se mide después de generar.",
                "",
                f"El control registró **{scene['input_tokens']:,} tokens de entrada y {scene['output_tokens']:,} de salida** "
                f"en {scene['seconds']:.1f} s de llamadas. El total de análisis y control figura por fondo en el CSV.",
                f"[Resultados y contadores del control]({link('control-figuras.json')})",
                "",
                "| CE · ID NA | Estado del control | Tiempo | Entrada | Salida | Tokens de Qwen en total |",
                "| --- | --- | ---: | ---: | ---: | ---: |",
            ]
        )
        states = {
            "clear": "Sin figuras detectadas",
            "human": "Figura detectada",
            "uncertain": "Dudoso",
            "unavailable": "Sin resultado",
            "pending": "Sin revisar",
        }
        for row in rows:
            name = row["name"].replace("|", r"\|")
            lines.append(
                f"| {name} · {row['catalog_id']} | {states[row['scene_check']]} "
                f"| {row['scene_check_seconds']:.2f} | {row['scene_check_input_tokens']} "
                f"| {row['scene_check_output_tokens']} | {row['total_qwen_tokens']} |"
            )
        lines.append("")
    if any(row["ready_at_source"] == "estimated" for row in rows):
        lines.extend(
            [
                "Algunas revisiones antiguas ya tenían una decisión al exportar. Su hora de disponibilidad es aproximada "
                "y se calculó con el fin de la generación y la duración de la sincronización.",
                "",
            ]
        )
    if any(row["comfy_timing_source"] == "studio" for row in rows):
        lines.extend(
            [
                "Algunos trabajos ya no estaban en el historial de ComfyUI. Para esos casos el CSV indica el tiempo "
                "registrado por Art Studio, que puede incluir espera e ingesta.",
                "",
            ]
        )
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Evidence directory with the saved run.json")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    export(args.directory, args.report)


def export(directory: Path, report: Path) -> None:
    manifest = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    selected_ids = {entry["catalog_id"] for entry in manifest["entries"]}
    config = Settings()
    recorded_usage: dict[int, list[dict[str, Any]]] = defaultdict(list)
    with (config.data_dir / "ce-vision-usage.jsonl").open("rb") as journal:
        journal.seek(manifest["usage_offset_bytes"])
        for line in journal:
            call = json.loads(line)
            if call["catalog_id"] in selected_ids:
                recorded_usage[call["catalog_id"]].append(call)
    rows = []
    columns = 5
    canvas = Image.new(
        "RGB", (columns * 210, ((len(manifest["entries"]) + columns - 1) // columns) * 140), "#1b2028"
    )
    labels = ImageDraw.Draw(canvas)
    with (
        httpx.Client(base_url=f"http://127.0.0.1:{config.app_port}", trust_env=False, timeout=30) as studio,
        httpx.Client(base_url=config.comfyui_base_url, trust_env=False, timeout=30) as comfy,
    ):
        campaign = studio.get(API).raise_for_status().json()
        indexed = {entry["id"]: entry for entry in studio.get(f"{API}/entries").raise_for_status().json()}
        entries = [indexed[item["id"]] for item in manifest["entries"]]
        if any(entry["stage"] not in {"review", "approved", "rejected"} for entry in entries):
            raise SystemExit("The selected batch must be complete before exporting")
        for index, entry in enumerate(entries):
            row, thumbnail = completed_row(
                entry, recorded_usage[entry["catalog"]["catalog_id"]], studio, comfy
            )
            rows.append(row)
            with Image.open(BytesIO(thumbnail)) as preview:
                preview.thumbnail((198, 112))
                left, top = index % columns * 210 + 6, index // columns * 140 + 4
                canvas.paste(preview, (left, top))
                name = row["name"]
                while labels.textlength(name) > 198:
                    name = name.rstrip("…")[:-1] + "…"
                labels.text((left, top + 114), name, fill="white")
    started = datetime.fromisoformat(manifest["started_at"])
    finished = max(datetime.fromisoformat(row["ready_at"]) for row in rows)
    bogota = timezone(timedelta(hours=-5), "Bogotá")
    summary = {
        "started_local": started.astimezone(bogota).strftime("%Y-%m-%d %H:%M:%S"),
        "finished_local": finished.astimezone(bogota).strftime("%H:%M:%S"),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "batch_seconds": round((finished - started).total_seconds(), 3),
        "categories": dict(Counter(row["category"] for row in rows)),
        "tokens": {
            "input": sum(row["input_tokens"] for row in rows),
            "output": sum(row["output_tokens"] for row in rows),
            "calls": sum(row["qwen_calls"] for row in rows),
            "failed_calls": sum(row["qwen_failed_calls"] for row in rows),
            "calls_without_full_counts": sum(row["qwen_calls_without_full_counts"] for row in rows),
        },
        "averages_s": {
            key: round(mean(row[key] for row in rows), 3)
            for key in (
                "analysis_stage_s",
                "all_qwen_calls_s",
                "comfy_s",
                "sync_s",
                "processing_s",
                "queue_to_review_s",
            )
        },
        "bytes": sum(row["r2_bytes"] for row in rows),
        "objects": sum(row["r2_files"] for row in rows),
        "remaining": campaign["remaining"],
        "r2_spot_checks": audit_sample(rows, config),
    }
    screen = directory / "control-figuras.json"
    if screen.exists():
        audit = json.loads(screen.read_text(encoding="utf-8"))
        by_revision = {item["revision_id"]: item for item in audit["rows"]}
        for row in rows:
            checks = [item for item in audit["attempts"] if item["catalog_id"] == row["catalog_id"]]
            final = by_revision.get(row["revision_id"], {})
            row["scene_check"] = final.get("result", "pending")
            row["scene_check_seconds"] = round(sum(item["seconds"] for item in checks), 3)
            row["scene_check_input_tokens"] = sum(item["input_tokens"] or 0 for item in checks)
            row["scene_check_output_tokens"] = sum(item["output_tokens"] or 0 for item in checks)
            row["total_qwen_tokens"] = (
                row["input_tokens"]
                + row["output_tokens"]
                + row["scene_check_input_tokens"]
                + row["scene_check_output_tokens"]
            )
        summary["scene_check"] = {
            "results": dict(Counter(row["scene_check"] for row in rows)),
            "seconds": round(sum(row["scene_check_seconds"] for row in rows), 3),
            "input_tokens": sum(row["scene_check_input_tokens"] for row in rows),
            "output_tokens": sum(row["scene_check_output_tokens"] for row in rows),
            "calls_without_full_counts": sum(
                call["input_tokens"] is None or call["output_tokens"] is None for call in audit["attempts"]
            ),
        }
    with (directory / "metricas-por-imagen.csv").open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (directory / "metricas.json").write_text(
        json.dumps({"summary": summary, "rows": rows, "usage": recorded_usage}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    canvas.save(directory / "fondos.jpg", quality=90)
    write_report(summary, rows, directory, report)
    print(
        json.dumps(
            {key: value for key, value in summary.items() if key != "r2_spot_checks"}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    main()
