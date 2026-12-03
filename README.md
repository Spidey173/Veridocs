# Veridocs

[![CI](https://github.com/Spidey173/Veridocs/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Veridocs/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-336791?logo=postgresql&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

Veridocs is a full-stack document intelligence and verification workspace for contracts, invoices, and operational reports. It combines hybrid vector + full-text retrieval, clause-level redline comparison, structured field extraction with verbatim evidence quotes, knowledge graph discovery, and claim-level citation verification inside an interactive PDF/text review workspace.

---

## Demo

![Veridocs Workspace](docs/demo.png)

---

## Core Capabilities

- **Verified Cited Q&A (`POST /api/query/stream`)**: Hybrid dense (`pgvector` HNSW / SQLite) + sparse full-text retrieval fused via Reciprocal Rank Fusion (RRF), section-path boosting, optional CrossEncoder reranking, clickable `[N]` citations linked to source PDF pages, and post-generation claim verification (heuristic overlap by default, optional `CrossEncoder` NLI).
- **Multi-Format Ingestion & OCR (`POST /api/documents/upload`, `POST /api/upload`)**: Parses PDF (`PyMuPDF` / `pypdf` / optional `Docling`), Word (`.docx` / `.doc` with headless LibreOffice conversion), plain text, and images (`.png`, `.jpg`, `.tiff`), automatically falling back to image preprocessing (deskew + adaptive thresholding) and `Tesseract OCR` when native text layers fall below `OCR_TEXT_LAYER_MIN_CHARS`.
- **Schema Extraction & Anomaly Flags (`GET /api/documents/{document_id}/extraction`, `/flags`)**: Extracts domain-specific schemas (contracts, invoices, research papers, resumes) with verbatim quote checks, arithmetic invoice balancing (`subtotal + tax == total`), manual audit overrides (`user_edits` preserved separately), and rule-based financial/temporal anomaly flags.
- **Clause-Level Contract Comparison (`POST /api/comparisons`)**: Segments clauses, aligns sections via cosine cost matrices and the Hungarian algorithm (`scipy.optimize.linear_sum_assignment`), computes word-level redline diffs, and exports Markdown redline reports.
- **Entity Knowledge Graph & Workspace Analytics (`GET /api/documents/{document_id}/graph`, `GET /api/analytics`)**: Resolves party aliases via legal-suffix stripping + `rapidfuzz`, answers relational queries via graph context injection, and aggregates daily workspace analytics.
- **Bring Your Own Key (BYOK)**: Optional browser-stored OpenAI/Groq key passed per query request in `X-LLM-API-Key` (with `X-OpenAI-Key` accepted as a supported alias) to bypass public demo query rate quotas without persisting user keys server-side.

---

## System Architecture

```mermaid
flowchart LR
    UI["Next.js 16 + React 19 UI"] -->|"REST + SSE (/api/*)"| API["FastAPI Backend (Non-Blocking Async Routers)"]
    API -->|"Jobs & SSE Pub/Sub"| RQ["Redis 7 + RQ Worker (ThreadPool Fallback)"]
    API -->|"Atomic Sliding-Window Rate Limit"| RL["Redis ZSET Lua Limiter (In-Memory Fallback)"]
    API -->|"Dense Vector + FTS + Graph"| DB[("PostgreSQL 16 + pgvector / SQLite Fallback")]
    RQ -->|"PyMuPDF, Tesseract OCR, Fastembed (384d)"| DB
    API -->|"Async Streaming QA"| LLM["OpenAI-Compatible LLM"]
```

### Modular Backend Structure (`backend/`)

- `backend/api/uploads.py`: Sync batch upload (`POST /api/upload`), async queued upload (`POST /api/documents/upload`), failed-job retry (`POST /api/documents/{document_id}/retry`), PDF/text serving (`/api/documents/{session_id}/pdf`, `/text`), and async starter-question generation.
- `backend/api/enrichment.py`: Extracted tables, vision pages, entities, structured schema extraction GET/PUT, document type overrides (`PATCH /api/documents/{document_id}/type`), and anomaly flags.
- `backend/api/reports.py`: Map-reduce summaries, comprehensive cited intelligence reports, and Markdown/PDF/DOCX exports.
- `backend/api/documents.py`: Document status/SSE progress stream (`/api/documents/{document_id}/events`), session lifecycle, and router aggregation.
- `backend/api/query.py`, `comparisons.py`, `graph.py`, `analytics.py`, `system.py`: Hybrid RAG streaming, Hungarian contract diffing, knowledge graph queries, cross-document search/analytics, and DB/Redis health telemetry (`GET /api/health`).

---

## Ingestion & OCR Benchmark (Measured Output)

Measured via `PYTHONPATH=backend .venv/bin/python evals/ingestion_eval.py` against all 11 fixtures in `tests/fixtures/` (full table in [`evals/results.md`](evals/results.md)):

- **Detected OCR Engine**: `Tesseract OCR (tesseract 5.5.5)` with `PyMuPDF 1.25.1` + `pytesseract 0.3.13`
- **Digital Text-Layer Fixtures (6 documents)**: **100.0%** mean character accuracy; **100.0%** table cell extraction across all tabular fixtures (`table_doc.pdf`, `financial_report.pdf`, `balance_sheet.pdf`, `service_tiers.pdf`)
- **Scanned PDF & Image Fixtures (5 documents)**: **5 / 5 (100.0%)** successful OCR extractions, **0** failures, **89.6%** mean normalized character accuracy (from `86.2%` on noisy/receipt scans to `93.3%` on scanned notices)
- **Overall Mean Character Accuracy (11 documents)**: **95.3%**

> Re-run anytime with `make eval`. When no local OCR engine is available, Veridocs does not return synthetic placeholder text and reports empty OCR extraction honestly.

---

## Quick Start

### Option 1: Docker Compose (PostgreSQL 16 + pgvector + Redis + Tesseract)

```bash
git clone https://github.com/Spidey173/Veridocs.git
cd Veridocs
cp .env.example .env
# Add OPENAI_API_KEY, GROQ_API_KEY, or LLM_API_KEY + LLM_BASE_URL in .env
docker compose up --build
```

- Frontend UI: `http://localhost:3000`
- FastAPI OpenAPI / Swagger UI: `http://localhost:8000/docs`
- Health Check: `http://localhost:8000/api/health`

### Option 2: Local Development (SQLite + ThreadPoolExecutor Fallbacks)

Prerequisites: **Node.js >= 20** (pinned in [`.nvmrc`](.nvmrc)) and **Python 3.11** (pinned in [`.python-version`](.python-version)).

```bash
# Runs across macOS, Linux, and Windows (auto-bootstraps .venv via scripts/dev.js)
npm ci
npm run dev
```

Or create/manage the virtualenv manually before starting:

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Windows (PowerShell)
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

- **Optional system dependencies for OCR & Office PDF preview**:
  - macOS: `brew install tesseract libreoffice`
  - Ubuntu/Debian: `sudo apt-get install -y tesseract-ocr tesseract-ocr-eng libreoffice-writer`
  - Windows: install Tesseract OCR / LibreOffice and set `TESSERACT_CMD` / `LIBREOFFICE_BIN` in `.env` if those binaries are not on your `PATH`.

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for testing, profiling, and linting commands (`make lint`, `make test`, `make build`).

---

## Configuration & Deployment

| Variable | Default / Required | Purpose |
| :--- | :--- | :--- |
| `DATABASE_URL` | Compose: `postgresql://veridocs:veridocs@postgres:5432/veridocs`; Local: SQLite | Primary DB and vector store (`pgvector` HNSW + GIN in Postgres) |
| `REDIS_URL` | `redis://redis:6379/0` | Background RQ job queue, SSE pub/sub, and distributed sliding-window rate limits |
| `UPLOAD_DIR` / `DATA_DIR` | `./backend/uploads` / `./backend/data` | Persistent storage for uploaded files and runtime artifacts |
| `FRONTEND_ORIGIN` / `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Explicit allowed origins for browser CORS (required in production) |
| `NEXT_PUBLIC_API_URL` / `BACKEND_URL` | `http://localhost:8000` | Backend HTTPS origin used by browser requests and Next.js `/api/*` rewrites |
| `WEB_CONCURRENCY` | `1` | Uvicorn workers (`> 1` requires `DATABASE_URL=postgresql://...` + Redis) |
| `REDIS_RATE_LIMIT_ENABLED` | `true` | Enables atomic Lua sorted-set rate limiting across workers (falls back to memory) |
| `TRUSTED_PROXIES` | *(empty)* | Comma-separated proxy IPs/CIDRs trusted for `X-Forwarded-For` IP extraction |
| `LLM_API_KEY` / `OPENAI_API_KEY` / `GROQ_API_KEY` | Required for live LLM generation (or `OLLAMA_BASE_URL`) | OpenAI-compatible credentials (or provide per-request BYOK key in UI) |

Container configuration, persistent storage requirements, and BYOK operational notes are documented in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

---

## Security Model & Known Scope Limitations

- **Implemented Controls**:
  - Canonical upload path containment and symlink escape protection inside `UPLOAD_DIR` (`backend/core/path_security.py`).
  - Strict `session_id` format checks, filename sanitization (255-char cap, null-byte and separator stripping), 15 MB size limits, 50-page PDF caps, and extension-to-magic-byte verification at upload boundaries (`backend/services/ingestion/router.py`).
  - Distributed Redis Lua sliding-window rate limiter with automatic in-memory fallback (`backend/core/rate_limiter.py`) and anti-spoofing right-to-left `TRUSTED_PROXIES` IP resolution. Note: when Redis is disabled or unreachable, rate limits revert to per-process memory and are not shared across multiple workers.
  - Non-leaking HTTP 500 error responses on `/api/query`, `/api/query/stream`, and `/api/documents/{document_id}/report`.
  - BYOK API keys reside in browser `localStorage` only and travel per query request via `X-LLM-API-Key` (with `X-OpenAI-Key` supported as an alias) without server-side persistence or logging (always deploy behind TLS in production).
  - Standards-compliant CORS handling (`build_cors_config()` never combines wildcard `*` with `allow_credentials=True`).
- **Scope Limitations (Single-Workspace Demo)**:
  - Endpoints do not currently enforce user authentication, RBAC, or per-user tenant isolation. Any caller possessing a `session_id` or `document_id` can access or modify that resource.
  - Workspace library endpoints (`POST /api/search` with `scope="library"`, `GET /api/graph`, `GET /api/analytics`) intentionally operate across all workspace documents.

---

## Documentation

- [`docs/API.md`](docs/API.md) — OpenAPI-verified `/api/*` endpoint catalog (plus live Swagger UI at `/docs`)
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — Docker Compose configuration, environment variables, persistent storage, and BYOK security notes
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Ingestion, hybrid RRF retrieval, verification, and streaming architecture
- [`docs/COMPARISON.md`](docs/COMPARISON.md), [`docs/EXTRACTION.md`](docs/EXTRACTION.md), [`docs/GRAPH.md`](docs/GRAPH.md) — Subsystems specification
- [`docs/EVALUATION.md`](docs/EVALUATION.md) & [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) — Offline evals & profiling methodology
