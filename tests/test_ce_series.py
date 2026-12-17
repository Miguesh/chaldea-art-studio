import csv
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from scripts import run_ce_batch as runner


class Studio:
    def __init__(self, total):
        self.rows = {f"entry-{n}": self.entry(n) for n in range(total)}
        self.phase = "review"
        self.expansions = []
        self.rejections = 0
        self.drop_regenerate_once = False

    @staticmethod
    def entry(n):
        return {
            "id": f"entry-{n}",
            "stage": "available",
            "slot": None,
            "error": None,
            "attempts": [],
            "catalog": {"catalog_id": n, "name": f"CE {n}", "category": ("event", "gift")[n % 2]},
        }

    def respond(self, request):
        path = request.url.path.removeprefix(runner.API)
        if request.method == "GET":
            if not path:
                return httpx.Response(
                    200,
                    json={
                        "remaining": sum(row["slot"] is None for row in self.rows.values()),
                        "phase": self.phase,
                    },
                )
            if path == "/entries":
                rows = list(self.rows.values())
                if request.url.params.get("pilot") != "false":
                    rows = sorted(
                        (row for row in rows if row["slot"] is not None), key=lambda row: row["slot"]
                    )
                return httpx.Response(200, json=rows)
            return httpx.Response(200, json=self.rows[path.rsplit("/", 1)[-1]])
        if path == "/expansion":
            data = json.loads(request.content)
            ids = data["catalog_ids"]
            assert data["allow_pending_review"] and data["confirm_user_approval"]
            assert self.phase == "review" and len(ids) <= 50
            offset = sum(row["slot"] is not None for row in self.rows.values())
            for position, key in enumerate(ids, offset + 1):
                row = self.rows[f"entry-{key}"]
                assert row["stage"] == "available"
                row.update(slot=position, stage="analysis_queued")
            self.expansions.append(ids)
            self.phase = "prepared"
        elif path == "/run/resume":
            for row in self.rows.values():
                if row["stage"] in {"analysis_queued", "brief_ready"}:
                    number = len(row["attempts"]) + 1
                    revision = f"{row['id']}-{number}"
                    row["attempts"].insert(0, {"id": revision, "revision_id": revision})
                    row["stage"] = "review"
            self.phase = "review"
        else:
            row = self.rows[path.split("/")[2]]
            data = json.loads(request.content)
            if data["action"] == "reject":
                assert data["attempt_id"] == row["attempts"][0]["id"] and row["stage"] == "review"
                row["stage"] = "rejected"
                self.rejections += 1
            elif data["action"] == "regenerate":
                if self.drop_regenerate_once:
                    self.drop_regenerate_once = False
                    raise httpx.ReadError("interrupted between editorial actions", request=request)
                assert row["stage"] == "rejected"
                row["stage"] = "brief_ready"
                self.phase = "paused"
        return httpx.Response(200, json={})

    def client(self):
        return httpx.Client(base_url="http://studio.test", transport=httpx.MockTransport(self.respond))

    def screen(self, directory, result="clear"):
        manifest = json.loads((directory / "run.json").read_text(encoding="utf-8"))
        return {
            "rows": [
                {
                    "catalog_id": item["catalog_id"],
                    "result": result,
                    "revision_id": self.rows[item["id"]]["attempts"][0]["revision_id"],
                }
                for item in manifest["entries"]
            ]
        }


def fake_export(directory: Path, _report: Path) -> None:
    manifest = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    rows = [
        {
            "catalog_id": item["catalog_id"],
            "name": item["name"],
            "all_qwen_calls_s": 7,
            "all_successful_comfy_s": 11,
            "all_recorded_sync_s": 5,
            "scene_check_seconds": 2,
            "total_qwen_tokens": 200,
        }
        for item in manifest["selection"]
    ]
    counts = {"calls_without_full_counts": 0}
    (directory / "metricas.json").write_text(
        json.dumps({"rows": rows, "summary": {"tokens": counts, "scene_check": counts}}), encoding="utf-8"
    )


def test_series_resumes_413_without_duplicate_or_admitting_new_entries(tmp_path, monkeypatch):
    studio = Studio(413)
    interrupted = True

    def check(directory, _config):
        nonlocal interrupted
        if interrupted and directory.name == "lote-02":
            interrupted = False
            raise KeyboardInterrupt
        return studio.screen(directory)

    monkeypatch.setattr(runner, "check", check)
    monkeypatch.setattr(runner, "export", fake_export)
    directory = tmp_path / "pending-413"
    directory.mkdir()
    settings = SimpleNamespace(data_dir=tmp_path, ce_source_manifest=tmp_path / "fixture.json")
    with studio.client() as client:
        plan = runner.series_plan(client, directory.name)
        assert [len(batch["selection"]) for batch in plan["batches"]] == [50] * 8 + [13]
        with pytest.raises(KeyboardInterrupt):
            runner.execute_series(client, directory, settings, plan, resume=False)
        plan = json.loads((directory / "serie.json").read_text(encoding="utf-8"))
        assert plan["completed"] == ["lote-01"]
        assert len(studio.expansions) == 2
        studio.rows["entry-414"] = studio.entry(414)
        runner.execute_series(client, directory, settings, plan, resume=True)
        runner.execute_series(client, directory, settings, plan, resume=True)
    expanded = [item for batch in studio.expansions for item in batch]
    assert len(studio.expansions) == 9 and len(expanded) == 413 and set(expanded) == set(range(413))
    with (directory / "metricas-por-fondo.csv").open(encoding="utf-8-sig") as source:
        rows = list(csv.DictReader(source))
    assert {int(row["catalog_id"]) for row in rows} == set(expanded)
    assert sum(int(row["total_qwen_tokens"]) for row in rows) == 82_600


def test_scene_replacement_can_resume_between_reject_and_regenerate(tmp_path):
    studio = Studio(1)
    row = studio.rows["entry-0"]
    row.update(slot=1, stage="review", attempts=[{"id": "first", "revision_id": "first"}])
    manifest = {"scene_replacements": [{"id": row["id"], "attempt_id": "first", "note": "Figura humana"}]}
    path = tmp_path / "run.json"
    runner.save(path, manifest)
    studio.drop_regenerate_once = True
    with studio.client() as client:
        with pytest.raises(httpx.ReadError):
            runner.stage_scene_replacements(client, path, manifest)
        assert row["stage"] == "rejected" and studio.rejections == 1
        manifest = json.loads(path.read_text(encoding="utf-8"))
        runner.stage_scene_replacements(client, path, manifest)
    assert row["stage"] == "brief_ready" and studio.rejections == 1
    assert json.loads(path.read_text(encoding="utf-8"))["scene_replacements"] == []


def test_series_stops_before_next_batch_after_two_scene_replacements(tmp_path, monkeypatch):
    studio = Studio(51)
    monkeypatch.setattr(runner, "check", lambda directory, _config: studio.screen(directory, "human"))
    monkeypatch.setattr(runner, "export", fake_export)
    directory = tmp_path / "screen"
    directory.mkdir()
    with studio.client() as client:
        plan = runner.series_plan(client, directory.name)
        with pytest.raises(RuntimeError, match="requiere revisión"):
            runner.execute_series(
                client,
                directory,
                SimpleNamespace(data_dir=tmp_path, ce_source_manifest=tmp_path / "fixture.json"),
                plan,
                resume=False,
            )
    assert len(studio.expansions) == 1 and studio.rejections == 100
    assert plan["completed"] == []
    assert "0 de 51 fondos" in (directory / "informe.md").read_text(encoding="utf-8")


def test_resume_leaves_failed_entry_pinned_while_catalog_is_offline(tmp_path, monkeypatch):
    studio = Studio(1)
    row = studio.rows["entry-0"]
    row.update(slot=1, stage="analysis_failed")
    row["catalog"]["catalog_revision"] = "3f038c"
    studio.phase = "paused"
    runner.save(
        tmp_path / "run.json",
        {
            "name": "blocked",
            "selection": runner.selected_entries([row]),
            "entries": [{"id": row["id"], "slot": 1, "catalog_id": 0}],
        },
    )
    with studio.client() as client:

        def no_listener(request):
            assert request.url.path == "/api/v1/gallery/NA/essences/0"
            assert request.url.params.get("revision") == "3f038c"
            raise httpx.ConnectError("no listener", request=request)

        original_client = httpx.Client
        monkeypatch.setattr(
            runner.httpx,
            "Client",
            lambda **kwargs: original_client(transport=httpx.MockTransport(no_listener), **kwargs),
        )
        settings = SimpleNamespace(
            data_dir=tmp_path, ce_source_manifest=None, ce_source_url="http://127.0.0.1:8765"
        )
        with pytest.raises(RuntimeError, match=r"No hay conexión con CHALDE\.AI"):
            runner.execute(
                client,
                tmp_path,
                settings,
                name="blocked",
                count=1,
                allow_pending_review=True,
                inspect_scenes=True,
                retry_failed=True,
            )
    assert row["stage"] == "analysis_failed" and studio.phase == "paused"


def test_monitor_waits_for_campaign_to_leave_generation_after_last_sync(monkeypatch):
    studio = Studio(1)
    row = studio.rows["entry-0"]
    row.update(slot=1, stage="review")
    studio.phase = "generating"
    waits = []

    def next_tick(seconds):
        waits.append(seconds)
        studio.phase = "review"

    monkeypatch.setattr(runner, "sleep", next_tick)
    with studio.client() as client:
        runner.monitor(client, runner.selected_entries([row]))
    assert waits == [5]
