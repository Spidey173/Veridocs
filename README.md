# Veridocs

[![CI](https://github.com/Spidey173/Veridocs/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Veridocs/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

Document Q&A and review workspace for teams working with contracts, invoices, and reports that verifies every answer against its source pages.

## Demo

Live demo: *Not deployed yet (runs locally via Docker Compose or `npm run dev`).*

![Veridocs Workspace](docs/demo.png)

## Key Features

- **Verify answers against source pages**: Ask questions in chat and click inline `[N]` citations to jump to the exact page, inspect claim-level grounding checks, and see warnings for low-confidence scans.
- **Extract key fields and catch errors**: Pull structured fields (parties, dates, totals, line items) with verbatim source quotes and flag invoice math mismatches, date inconsistencies, and metadata anomalies.
- **Compare contract versions**: Align clauses across two agreements to spot modified, added, or missing obligations and export a Markdown redline report.
- **Search and summarize across files**: Upload PDFs, Word documents (`.docx`/`.doc`), images, or `.txt` files, explore entity relationships, search across your whole library, and export cited summaries or risk reports (Markdown, PDF, DOCX).

## Tech Stack

Python 3.11, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 (`pgvector`), Redis + RQ, Fastembed (`BAAI/bge-small-en-v1.5`), PyPDF/PyMuPDF/RapidOCR, Next.js 16, React 19, TypeScript, Tailwind CSS, Zustand.

## Quick Start

```bash
git clone https://github.com/Spidey173/Veridocs.git
cd Veridocs
cp .env.example .env
# Add your LLM key (OPENAI_API_KEY, GROQ_API_KEY, or LLM_API_KEY + LLM_BASE_URL) in .env
docker compose up --build
```

Open the web UI at `http://localhost:3000` and interactive Swagger API docs at `http://localhost:8000/docs`. For local SQLite development without Docker, testing (`make test`), and linting (`make lint`), see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

| Variable | Default / Required | Purpose |
| :--- | :--- | :--- |
| `LLM_API_KEY` / `OPENAI_API_KEY` / `GROQ_API_KEY` | Required for LLM Q&A (or set `OLLAMA_BASE_URL`) | OpenAI-compatible provider credentials |
| `LLM_BASE_URL` / `LLM_MODEL` | `https://api.groq.com/openai/v1` / `openai/gpt-oss-120b` in Compose | Provider endpoint and chat model |
| `DATABASE_URL` | Compose: PostgreSQL (`pgvector`); Local: SQLite | Primary database and vector store |
| `REDIS_URL` | `redis://redis:6379/0` (falls back to in-process threads locally) | Background job queue and SSE status stream |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Backend API base URL for the frontend |

See [.env.example](.env.example) for all optional parser, OCR, NLI, vision, and threshold settings.

## Architecture

```mermaid
flowchart LR
    UI["Next.js 16 UI"] -->|REST + SSE| API["FastAPI Backend"]
    API -->|Enqueue Jobs| RQ["Redis + RQ Worker (or ThreadPool)"]
    API -->|Vector + FTS + Graph| DB[("PostgreSQL + pgvector / SQLite")]
    RQ -->|Parse, OCR, Extract, Embed| DB
    API -->|Streaming QA| LLM["OpenAI-Compatible LLM"]
```

For full pipeline details, endpoint references, benchmarks, and development commands, see:
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — ingestion, hybrid RRF search, verification, extraction, comparison, and graph pipelines
- [docs/API.md](docs/API.md) — OpenAPI endpoint reference (also live at `/docs`)
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) — local SQLite setup, `make lint` / `make test`, and limitations
- [docs/EVALUATION.md](docs/EVALUATION.md) & [docs/PERFORMANCE.md](docs/PERFORMANCE.md) — offline eval suites and latency/memory benchmarks
