# Portfolio case study

**Miguesh · Data analysis, BI, data science and AI engineering**

Art Studio answers a concrete operational question. Given an asset received by a consumer, can we show which source and review decision produced it and prove that the delivered file matches that decision?

## Walk through a run

Follow the [README demo](../README.md#run-the-portfolio-demo). Three original geometric inputs go through the actual import, review and delivery APIs. Coastal Terrace has two revisions. Its first one visibly contains the synthetic review marker and is rejected. Its replacement is approved on the same asset identity. Glasshouse is approved and Night Platform remains pending. The API refuses an attempt to assign the pending revision. The consumer receives two approved versions with three WebPs each. The demo downloads all six files and compares SHA-256 and size with the manifest, then checks that the public manifest is empty.

```mermaid
flowchart LR
    A["Original master and provenance"] --> B["Asset and revision"]
    B --> C["Editorial decision"]
    C -->|Approved| D["Private assignment"]
    D --> E["Responsive WebP files"]
    E --> F["Consumer check with SHA-256"]
    B --> G["Revision fact table"]
    F --> H["Delivery fact table"]
```

## Data analysis and BI

| Metric | Definition | Expected demo value |
| --- | --- | --- |
| Approval among decided revisions | Approved revisions divided by approved plus rejected revisions | 2 of 3 |
| Assets covered by private delivery | Distinct delivered asset identities divided by distinct imported assets in the run | 2 of 3 |
| Pending review | Revisions awaiting an editorial decision at the end of the run | 1 |
| Delivery integrity | Delivered derivatives with matched SHA-256 divided by checked derivatives | 6 of 6 |
| Public exposure | Entries in the consumer's public manifest | 0 |

`revisions.csv` contains one row per `run_id` and `revision_id`. An asset can have multiple revisions. `derivatives.csv` contains one row per `run_id`, `assignment_id` and width. Multiple derivatives can refer to one revision. Link the files on `run_id` and `revision_id`, with a one-to-many relationship from revisions to derivatives. Preserve empty review timestamps for pending rows. In Power BI, import the two CSVs, set timestamps to date/time with timezone, and use KPI cards for coverage and integrity. A bar chart by review state shows the backlog. A second bar chart by width shows delivered bytes.

After loading the CSVs into SQLite as `revisions` and `derivatives`, these queries keep the two grains separate.

```sql
SELECT run_id,
       ROUND(100.0 * SUM(CASE WHEN review_status = 'approved' THEN 1 ELSE 0 END)
             / NULLIF(SUM(CASE WHEN review_status IN ('approved', 'rejected') THEN 1 ELSE 0 END), 0), 1)
           AS approval_pct_among_decided,
       SUM(CASE WHEN review_status = 'pending' THEN 1 ELSE 0 END) AS pending_revisions
FROM revisions
GROUP BY run_id;

SELECT run_id, CAST(width_px AS INTEGER) AS width_px,
       COUNT(*) AS derivatives, SUM(CAST(bytes AS INTEGER)) AS total_bytes,
       SUM(CAST(checksum_ok AS INTEGER)) AS verified_derivatives
FROM derivatives
GROUP BY run_id, CAST(width_px AS INTEGER)
ORDER BY run_id, width_px;
```

`automated_review_elapsed_ms` measures the time between import and the scripted decision. `local_fetch_ms` measures a local request within the smoke run. These fields show how to instrument the pipeline. They do not estimate human review time, production latency or model accuracy.

## Data science and AI engineering

The optional AI pipeline sends an eligible source image to Ollama, validates the brief against a schema, records token counts per attempt and retries a malformed response with a compact contract. The worker validates a versioned ComfyUI graph before submission and reconciles provider jobs against persisted state. These components are separate from editorial approval.

Run the focused fixtures with the development dependencies installed.

```sh
uv run --locked python -m pytest tests/test_ce_pipeline.py -k "ollama or generated_scene_screen or pilot_storage"
```

The fixtures exercise malformed responses, truncated briefs, retry telemetry, scene screening and a simulated generation-to-storage handoff. They validate behavior under controlled inputs. To evaluate model quality, use a separate labeled set of environments with a written rubric for usable scenes and human figures. Compare output validity, rejection reason, precision and recall against the labels. Report token cost and elapsed time per accepted output with each model and workflow version. This is the next experiment, and the portfolio demo makes no claim about those results.

For a hiring walkthrough, start with the review and delivery output. Show the revision key in both tables, explain the denominator used in one metric and finish with the AI contract test.
