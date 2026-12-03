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

## Known Limitations & Security Model

Veridocs is intended for **single-workspace / local or demo deployments** rather than multi-tenant production hosting.

### Implemented Security Controls
- **Upload & Download Path Containment**: All file reads, writes, and deletions validate `session_id` and filename inputs and verify resolved canonical paths stay strictly inside `UPLOAD_DIR` (`backend/core/path_security.py`), blocking `../`, Windows separators, null bytes, absolute paths, and escaping symlinks.
- **Upload Validation**: Both frontend (`DropZone.tsx`) and backend (`MAX_FILE_SIZE_MB=15`, `MAX_PDF_PAGES=50`, magic-byte inspection) enforce the 15 MB size cap and allowed formats.
- **CORS Safety**: Configured origins enable credentials only when no wildcard (`*`) is present; empty/whitespace-only origin settings fall back to wildcard `["*"]` with `allow_credentials=False`.

### Known Demo Limitations (Required Before Multi-User Production)
- **No Authentication or Authorization**: There is no user login, token validation, or role-based access control.
- **No Session Ownership Enforcement**: Session IDs and document IDs are not bound to authenticated users; any caller possessing an ID can access or delete that resource.
- **Cross-Session Library Search & Analytics**: `POST /api/search` (when `scope="library"` or `session_id` is omitted), `GET /api/graph`, and `GET /api/analytics` query across all documents stored in the workspace.
- **Per-Process In-Memory Rate Limiter**: `backend/core/rate_limiter.py` tracks sliding windows in local Python memory. Multi-worker Uvicorn/Gunicorn or horizontally scaled deployments must replace this with a shared store (such as Redis) or an upstream API gateway.

### Runtime & Feature Defaults
- **Local vs. CI Database Scope**: `make test` defaults to SQLite locally; PostgreSQL 16 + `pgvector` and Redis/RQ integration tests run in CI (`backend-postgres-pgvector-tests`) and via `docker compose up --build`.
- **CPU Embedding Throughput**: Without a GPU, `BAAI/bge-small-en-v1.5` ONNX CPU inference accounts for ~85% of multi-page PDF ingestion latency (~8.5s median for a 50-page digital PDF).
- **Optional Feature Flag Defaults**: Both `NLI_ENABLED` and `VISION_ENABLED` default to `false` across `backend/core/config.py`, `.env.example`, and documentation. Enabling `NLI_ENABLED=true` downloads and runs `CrossEncoder` inference; enabling `VISION_ENABLED=true` sends flagged pages to a configured vision-capable LLM endpoint.
- **OCR Engine**: Scanned PDFs and images use Tesseract OCR (or optional `rapidocr_onnxruntime` if installed). When no OCR engine is installed, OCR honestly returns empty output rather than synthetic text.
- **Offline Fallback Mode**: Without an LLM API key configured, Q&A notices explain that no LLM is configured, and summarization, comparison explanations, and schema extraction fall back to deterministic heuristics.
