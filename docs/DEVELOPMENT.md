# Local Development, Testing & Caveats

## Local Development (SQLite + In-Process Worker)

Start both the FastAPI backend and Next.js frontend with one command (creates `.venv`, installs `requirements.txt`, and copies `.env.example` to `.env` if missing):

```bash
npm install
npm run dev   # or: make dev
```

Or run services manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
alembic upgrade head
PYTHONPATH=backend uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir backend
```

In a second terminal:

```bash
npm run dev:frontend
```

## Testing, Linting & Evaluations

```bash
make lint    # ruff check + ruff format --check + mypy backend + eslint + tsc --noEmit
make format  # ruff format backend scripts evals
make test    # 90 backend pytest tests (SQLite) + 19 frontend vitest tests
make eval    # Run ingestion benchmark suite (evals/ingestion_eval.py)
make build   # Production Next.js webpack build
```

For full benchmark numbers and latency/memory measurements, see [EVALUATION.md](EVALUATION.md) and [PERFORMANCE.md](PERFORMANCE.md).

## Known Limitations

- **Local vs. CI Database Scope**: `make test` defaults to SQLite locally; PostgreSQL 16 + `pgvector` and Redis/RQ integration tests run in CI (`backend-postgres-pgvector-tests`) and via `docker compose up --build`.
- **CPU Embedding Throughput**: Without a GPU, `BAAI/bge-small-en-v1.5` ONNX CPU inference accounts for ~85% of multi-page PDF ingestion latency (~8.5s median for a 50-page digital PDF).
- **Verification Defaults**: `NLI_ENABLED` defaults to `false` (deterministic heuristic verification); enabling `NLI_ENABLED=true` downloads and runs `CrossEncoder` inference.
- **Offline Fallback Mode**: Without an LLM API key configured, Q&A notices explain that no LLM is configured, and summarization, comparison explanations, and schema extraction fall back to deterministic heuristics.
