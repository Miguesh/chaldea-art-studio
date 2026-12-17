# CHALDE.AI Art Studio

**A local data and AI pipeline for reviewing, versioning and delivering visual assets.**

Portfolio project by [Miguesh](https://github.com/Miguesh).

Art Studio records the lineage from an imported or generated master to a reviewed revision and the files delivered to a consumer. It pairs an editorial workflow with a persistent job queue, validation of model output and a versioned delivery API.

## Run the portfolio demo

Docker and Docker Compose are enough for the demo. The commands use an isolated Compose project and a local volume.

```sh
docker compose --env-file .env.example -p art-studio-demo up -d --build --wait
docker compose --env-file .env.example -p art-studio-demo exec -T studio python scripts/smoke-container.py --report-dir /state/portfolio
docker compose --env-file .env.example -p art-studio-demo cp studio:/state/portfolio/. ./portfolio-results
```

Open [the library](http://127.0.0.1:8766/#library) and search for **Coastal Terrace**, **Glasshouse** or **Night Platform**. Open Coastal Terrace to compare its rejected first revision with its approved replacement. The script writes the run ID and three files under `portfolio-results/`, ready to inspect or import into a BI tool.

| File | What to look for |
| --- | --- |
| `revisions.csv` | Four revisions across three assets, with source, review decision, timestamps and master checksum |
| `derivatives.csv` | Six delivered WebPs traced to two approved revisions, with dimensions, bytes, checksum and local fetch latency |
| `metrics.json` | Two approvals, one rejection, one pending revision, six checksum matches and zero public assets |

![Coastal Terrace approved revision with responsive derivative sizes and SHA-256 checksums](docs/assets/portfolio-demo.png)

The inputs and editorial decisions are synthetic. Delivery checks and timings are measured during the run. No model inference or GPU is required. The [portfolio case study](docs/portfolio.md) explains the metrics, SQL and how the AI integration is tested.

## What the project demonstrates

- **Data analysis and BI.** Define the grain of review and delivery events, track approval and delivery coverage, and reconcile every delivered file with the approved revision that produced it.
- **Data science.** Keep editorial outcomes and integrity checks distinct from model-quality labels. Validate structured model responses with controlled fixtures, record retries and token counts, and preserve missing observations.
- **AI engineering.** Integrate Ollama and ComfyUI behind adapters, validate generation graphs, track asynchronous jobs and reconcile provider responses with the local job and asset history.

The application uses Python, FastAPI, SQLAlchemy, Alembic, SQLite, React, TypeScript and Docker Compose. It supports local storage and a private S3-compatible store. The API serves responsive derivatives to a consumer and keeps editorial approval and distribution rights as separate states.

## Run with your own data

- [Docker, optional services and backups](docs/operations/docker.md)
- [Windows setup](docs/operations/windows.md)
- [Workflow registry and ComfyUI setup](docs/operations/workflows.md)
- [Architecture and data model](docs/architecture/overview.md)
- [CHALDE.AI integration contract](docs/integration/chaldeai.md)
- [Provenance and usage rights](docs/artistic/licensing.md)

When running with real data, keep `.env`, databases, assets and credentials in the local installation. The application is designed for personal use on loopback.

## License and attribution

Original Art Studio code and documentation are copyright 2026 Miguesh under the [MIT License](LICENSE). [Third-party notices](THIRD_PARTY_NOTICES.md) identify the bundled frontend dependencies and the separate terms for optional services and models.
