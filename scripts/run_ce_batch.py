"""Run a bounded Craft Essence batch through the local Art Studio API."""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import sleep
from typing import Any

import httpx
from filelock import FileLock, Timeout

from art_studio.config import Settings
from art_studio.integrations.chaldeai.essence_source import loopback
from scripts.check_ce_scenes import check
from scripts.report_ce_batch import export
from scripts.report_ce_series import write_series

API = "/api/v1/studio/craft-essences"
TERMINAL = {"review", "approved", "rejected"}
ACTIVE = {"analyzing", "generating"}
MAX_BATCH = 50
MAX_SCENE_REPLACEMENTS = 2
RETRYABLE = {"analysis_failed", "reanalysis_failed", "generation_failed", "sync_failed"}
ANALYSIS_STAGES = {
    "analysis_queued",
    "analyzing",
    "analysis_failed",
    "reanalysis_queued",
    "reanalyzing",
    "reanalysis_failed",
}


def check_analysis_source(settings: Settings, affected: dict[str, Any] | None = None) -> None:
    if settings.ce_source_manifest:
        return
    origin = loopback(settings.ce_source_url)
    path = "/api/v1/openapi.json"
    params = {}
    target = ""
    if affected is not None:
        catalog = affected["catalog"]
        path = f"/api/v1/gallery/NA/essences/{int(catalog['catalog_id'])}"
        params["revision"] = catalog["catalog_revision"]
        target = f" para {catalog['name']} ({catalog['catalog_id']}, revisión {catalog['catalog_revision']})"
    try:
        with httpx.Client(base_url=origin, timeout=8, trust_env=False) as source:
            source.get(path, params=params).raise_for_status()
    except httpx.RequestError as exc:
        raise RuntimeError(
            f"No hay conexión con CHALDE.AI en {origin}. "
            "Arranca el API de catálogo (scripts/Start-ChaldeaSource.ps1 en Windows) y usa -Resume."
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"CHALDE.AI respondió HTTP {exc.response.status_code}{target}. "
            "Comprueba que el catálogo fijado siga disponible antes de retomar."
        ) from exc


def request(client: httpx.Client, method: str, path: str, **options: Any) -> Any:
    response = client.request(method, API + path, **options)
    if response.is_error:
        try:
            detail = response.json().get("detail", "")
        except (AttributeError, ValueError):
            detail = ""
        raise RuntimeError(f"Art Studio {method} {path} returned {response.status_code}. {detail}")
    return response.json()


def choose(rows: list[dict[str, Any]], count: int, name: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["slot"] is None and row["stage"] == "available":
            groups[row["catalog"]["category"]].append(row)
    available = sum(map(len, groups.values()))
    if available < count:
        raise RuntimeError(f"Only {available} new eligible catalog identities remain.")
    groups_ordered = []
    for category in sorted(groups):
        group = sorted(
            groups[category],
            key=lambda row: sha256(f"{name}/{row['catalog']['catalog_id']}".encode()).digest(),
        )
        groups_ordered.append(deque(group))
    selected = []
    while len(selected) < count:
        for group in groups_ordered:
            if group:
                selected.append(group.popleft())
                if len(selected) == count:
                    break
    return selected


def save(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def identify(client: httpx.Client, selection: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {item["id"] for item in selection}
    return [item for item in request(client, "GET", "/entries", params={"limit": 1000}) if item["id"] in ids]


def selected_entries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"id": row["id"], "catalog_id": row["catalog"]["catalog_id"], "name": row["catalog"]["name"]}
        for row in rows
    ]


def monitor(client: httpx.Client, selection: list[dict[str, Any]]) -> None:
    signature = None
    failures = 0
    while True:
        try:
            state = request(client, "GET", "")
            rows = identify(client, selection)
        except (httpx.RequestError, RuntimeError) as exc:
            failures += 1
            if failures >= 12:
                raise RuntimeError(
                    "Art Studio is unavailable. Reopen it and rerun this same command."
                ) from exc
            sleep(5)
            continue
        failures = 0
        counts = Counter(row["stage"] for row in rows)
        current = (state["phase"], counts)
        if current != signature:
            print(state["phase"], dict(counts), flush=True)
            signature = current
        if (
            state["phase"] == "review"
            and len(rows) == len(selection)
            and all(row["stage"] in TERMINAL for row in rows)
        ):
            return
        if state["phase"] == "paused":
            issues = [f"{row['catalog']['name']}: {row['error']}" for row in rows if row["error"]]
            raise RuntimeError("\n".join([state.get("error") or "Batch paused.", *issues]))
        if state["phase"] not in ACTIVE:
            raise RuntimeError("El lote está sin terminar y el trabajador ya no tiene trabajo activo.")
        sleep(5)


def stage_scene_replacements(client: httpx.Client, path: Path, manifest: dict[str, Any]) -> None:
    pending = manifest.get("scene_replacements", [])
    if pending and request(client, "GET", "")["phase"] in ACTIVE:
        raise RuntimeError("Espera a que termine la ejecución activa antes de retomar los reemplazos.")
    for item in pending:
        route = f"/entries/{item['id']}"
        current = request(client, "GET", route)
        latest = current["attempts"][0]
        if latest["id"] != item["attempt_id"]:
            continue  # A new attempt already took the place of the rejected revision.
        if current["stage"] == "review":
            request(
                client,
                "POST",
                f"{route}/action",
                json={
                    "action": "reject",
                    "attempt_id": item["attempt_id"],
                    "note": item["note"],
                },
            )
            current = request(client, "GET", route)
        if current["stage"] == "rejected":
            request(client, "POST", f"{route}/action", json={"action": "regenerate"})
        elif current["stage"] not in {"brief_ready", "generating", "sync"}:
            raise RuntimeError(f"Revisa {current['catalog']['name']} en Studio antes de retomar.")
    if pending:
        manifest["scene_replacements"] = []
        save(path, manifest)


def scene_replacements(
    client: httpx.Client, selection: list[dict[str, Any]], screened: dict[str, Any]
) -> list[dict[str, Any]]:
    checked = {row["catalog_id"]: row for row in screened["rows"]}
    pending = []
    issues = []
    for item in selection:
        verdict = checked.get(item["catalog_id"], {})
        result = verdict.get("result")
        current = request(client, "GET", f"/entries/{item['id']}")
        attempts = current["attempts"]
        latest = attempts[0]
        same_revision = (
            verdict.get("revision_id") == latest["revision_id"] and latest["revision_id"] is not None
        )
        if result == "clear" and same_revision:
            continue
        if (
            result not in {"human", "uncertain"}
            or current["stage"] != "review"
            or not same_revision
            or len(attempts) > MAX_SCENE_REPLACEMENTS
        ):
            issues.append(item["name"])
            continue
        note = (
            "Se detectó una figura humana." if result == "human" else "Se detectó una posible figura humana."
        )
        pending.append(
            {"id": item["id"], "attempt_id": latest["id"], "note": f"Control de escenario: {note}"}
        )
    if issues:
        raise RuntimeError("El lote requiere revisión en Art Studio antes de avanzar: " + ", ".join(issues))
    return pending


def execute(
    client: httpx.Client,
    directory: Path,
    settings: Settings,
    *,
    name: str,
    count: int,
    allow_pending_review: bool,
    inspect_scenes: bool,
    planned_selection: list[dict[str, Any]] | None = None,
    enforce_scenery: bool = False,
    retry_failed: bool = False,
) -> None:
    path = directory / "run.json"
    if path.exists():
        manifest = json.loads(path.read_text(encoding="utf-8"))
        selection = manifest["selection"]
        if len(selection) != count or (planned_selection is not None and selection != planned_selection):
            raise RuntimeError("That batch name already belongs to a different count.")
    else:
        selection = planned_selection
        if selection is None:
            available = request(client, "GET", "/entries", params={"pilot": False, "limit": 1000})
            selection = selected_entries(choose(available, count, name))
        journal = settings.data_dir / "ce-vision-usage.jsonl"
        manifest = {
            "name": name,
            "selection": selection,
            "started_at": datetime.now(UTC).isoformat(),
            "usage_offset_bytes": journal.stat().st_size if journal.exists() else 0,
        }
        save(path, manifest)

    rows = identify(client, selection)
    source_checked = False
    if not rows:
        check_analysis_source(settings)
        source_checked = True
        request(
            client,
            "POST",
            "/expansion",
            json={
                "catalog_ids": [item["catalog_id"] for item in selection],
                "confirm_user_approval": True,
                "allow_pending_review": allow_pending_review,
            },
        )
        rows = identify(client, selection)
    if len(rows) != len(selection) or [row["id"] for row in rows] != [item["id"] for item in selection]:
        raise RuntimeError(
            "The stored selection does not match the staged Studio batch. Review it before resuming."
        )
    if "entries" not in manifest:
        manifest["entries"] = [
            {"id": row["id"], "slot": row["slot"], "catalog_id": row["catalog"]["catalog_id"]} for row in rows
        ]
        manifest["started_at"] = datetime.now(UTC).isoformat()
        save(path, manifest)
    report = directory / "informe.md"
    while True:
        stage_scene_replacements(client, path, manifest)
        rows = identify(client, selection)
        existing = request(client, "GET", "")
        if not all(row["stage"] in TERMINAL for row in rows) and existing["phase"] not in ACTIVE:
            if not source_checked and any(row["stage"] in ANALYSIS_STAGES for row in rows):
                affected = next(
                    (row for row in rows if row["stage"] in {"analysis_failed", "reanalysis_failed"}),
                    None,
                )
                check_analysis_source(settings, affected)
                source_checked = True
            if retry_failed:
                for row in rows:
                    if row["stage"] in RETRYABLE:
                        request(client, "POST", f"/entries/{row['id']}/action", json={"action": "retry"})
                retry_failed = False
            request(client, "POST", "/run/resume")
        monitor(client, selection)
        screened = check(directory, settings) if inspect_scenes else None
        export(directory, report)
        if not enforce_scenery or screened is None:
            break
        replacements = scene_replacements(client, selection, screened)
        if not replacements:
            break
        manifest["scene_replacements"] = replacements
        save(path, manifest)
        print(f"{name}: {len(replacements)} fondos vuelven a la cola después del control visual.", flush=True)
    print(f"Informe: {report.resolve()}", flush=True)


def series_plan(client: httpx.Client, name: str) -> dict[str, Any]:
    status = request(client, "GET", "")
    count = status["remaining"]
    available = request(client, "GET", "/entries", params={"pilot": False, "limit": 1000})
    remaining = selected_entries(choose(available, count, name))
    return {
        "name": name,
        "batches": [
            {
                "name": f"lote-{offset // MAX_BATCH + 1:02}",
                "selection": remaining[offset : offset + MAX_BATCH],
            }
            for offset in range(0, count, MAX_BATCH)
        ],
        "completed": [],
    }


def execute_series(
    client: httpx.Client, directory: Path, settings: Settings, plan: dict[str, Any], *, resume: bool
) -> None:
    batches = plan["batches"]
    ids = [row["id"] for batch in batches for row in batch["selection"]]
    if (
        plan["name"] != directory.name
        or len(ids) != len(set(ids))
        or any(
            batch["name"] != f"lote-{index:02}" or not 1 <= len(batch["selection"]) <= MAX_BATCH
            for index, batch in enumerate(batches, 1)
        )
        or plan["completed"] != [batch["name"] for batch in batches[: len(plan["completed"])]]
    ):
        raise RuntimeError("La selección guardada de la serie es inválida.")
    path = directory / "serie.json"
    save(path, plan)
    write_series(directory, plan)
    for batch in batches:
        name = batch["name"]
        if name in plan["completed"]:
            continue
        selection = batch["selection"]
        batch_dir = directory / name
        batch_dir.mkdir(exist_ok=True)
        print(f"{name}: {len(selection)} fondos.", flush=True)
        try:
            execute(
                client,
                batch_dir,
                settings,
                name=name,
                count=len(selection),
                allow_pending_review=True,
                inspect_scenes=True,
                planned_selection=selection,
                enforce_scenery=True,
                retry_failed=resume,
            )
        except (RuntimeError, httpx.HTTPError, SystemExit, KeyboardInterrupt):
            write_series(directory, plan)
            raise
        plan["completed"].append(name)
        save(path, plan)
        write_series(directory, plan)
    print(f"Informe consolidado: {(directory / 'informe.md').resolve()}", flush=True)


def describe_series(plan: dict[str, Any]) -> None:
    sizes = [len(batch["selection"]) for batch in plan["batches"]]
    print(f"Fondos del plan: {sum(sizes)}. Tamaños de lote: {', '.join(map(str, sizes)) or 'ninguno'}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--count", type=int, help="Cantidad de fondos entre 1 y 50")
    scope.add_argument(
        "--all-remaining", action="store_true", help="Planifica todos los fondos aún elegibles"
    )
    parser.add_argument(
        "--name", required=True, help="Nombre local único del lote (minúsculas, números y guiones)"
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--start", action="store_true", help="Autoriza ejecutar la selección")
    action.add_argument("--resume", action="store_true", help="Retoma la selección guardada para ese nombre")
    parser.add_argument(
        "--allow-pending-review", action="store_true", help="Autoriza mantener pendientes de lotes anteriores"
    )
    parser.add_argument(
        "--inspect-scenes", action="store_true", help="Inspecciona los fondos con Qwen al liberar la cola"
    )
    args = parser.parse_args()
    if args.count is not None and not 1 <= args.count <= MAX_BATCH:
        parser.error("--count debe estar entre 1 y 50")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", args.name):
        parser.error("--name debe tener hasta 48 caracteres en minúscula, números o guiones")
    settings = Settings()
    directory = settings.data_dir / "ce-evidence" / args.name
    series_file = directory / "serie.json"
    batch_file = directory / "run.json"
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{settings.app_port}", timeout=25, trust_env=False
        ) as client:
            if (args.all_remaining and batch_file.exists()) or (
                not args.all_remaining and series_file.exists()
            ):
                raise RuntimeError("Ese nombre pertenece a otro modo de ejecución.")
            saved = series_file if args.all_remaining else batch_file
            if args.resume and not saved.is_file():
                raise RuntimeError("No hay un plan guardado con ese nombre.")
            if not args.start and not args.resume:
                if args.all_remaining:
                    plan = (
                        json.loads(saved.read_text(encoding="utf-8"))
                        if saved.exists()
                        else series_plan(client, args.name)
                    )
                    describe_series(plan)
                    print("Previsualización. Añade --start para iniciar la serie.")
                    return 0
                if saved.exists():
                    planned = json.loads(saved.read_text(encoding="utf-8"))["selection"]
                    if len(planned) != args.count:
                        raise RuntimeError("That batch name already belongs to a different count.")
                else:
                    planned = [
                        row["catalog"]
                        for row in choose(
                            request(client, "GET", "/entries", params={"pilot": False, "limit": 1000}),
                            args.count,
                            args.name,
                        )
                    ]
                for row in planned:
                    print(row["catalog_id"], row["name"])
                print("Previsualización. Añade --start para iniciar la selección.")
                return 0
            directory.mkdir(parents=True, exist_ok=True)
            with FileLock(directory.parent / "runner.lock", timeout=0):
                if args.all_remaining:
                    plan = (
                        json.loads(saved.read_text(encoding="utf-8"))
                        if saved.exists()
                        else series_plan(client, args.name)
                    )
                    describe_series(plan)
                    execute_series(client, directory, settings, plan, resume=args.resume)
                else:
                    execute(
                        client,
                        directory,
                        settings,
                        name=args.name,
                        count=args.count,
                        allow_pending_review=args.allow_pending_review,
                        inspect_scenes=args.inspect_scenes,
                        retry_failed=args.resume,
                    )
    except (RuntimeError, httpx.HTTPError, Timeout) as exc:
        print(exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Seguimiento interrumpido. El trabajador de Art Studio conserva la cola.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
