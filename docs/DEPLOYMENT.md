# Veridocs Self-Hosted & Container Deployment Guide

Veridocs runs as a full-stack containerized system using Docker Compose ([`docker-compose.yml`](../docker-compose.yml)) backed by **PostgreSQL 16 + pgvector**, **Redis 7**, and persistent file storage (`UPLOAD_DIR`), or locally with SQLite and `ThreadPoolExecutor` fallbacks.

---

## 1. Environment Configuration

Copy `.env.example` and configure the runtime variables below:

| Variable | Required | Production Purpose |
| :--- | :---: | :--- |
| `DATABASE_URL` | Yes | PostgreSQL connection string (`postgresql://...`) with `pgvector` extension enabled (`CREATE EXTENSION vector`). Defaults to local SQLite when unset. |
| `REDIS_URL` | Yes | Redis connection string (`redis://...` or `rediss://...`) shared by RQ background jobs, SSE pub/sub events, and distributed sliding-window rate limiting. |
| `UPLOAD_DIR` | Yes | Persistent directory where uploaded PDF/DOCX/image files are saved so `/api/documents/{session_id}/pdf` and background worker retries can read them. |
| `DATA_DIR` | Yes | Runtime data directory mounted on persistent storage. |
| `FRONTEND_ORIGIN` / `CORS_ORIGINS` | Yes | Comma-separated explicit frontend origins. Never mix `*` with credentials (`build_cors_config()` enforces this). |
| `TRUSTED_PROXIES` | Recommended | Comma-separated IPs/CIDRs of trusted load balancers/reverse proxies so `get_client_ip()` reads `X-Forwarded-For` right-to-left safely without accepting spoofed client headers. |
| `REDIS_RATE_LIMIT_ENABLED` | Recommended | `true` (default). Uses atomic Redis sorted-set Lua sliding windows across Uvicorn workers; falls back safely to in-memory limiting during Redis outages. |
| `WEB_CONCURRENCY` | Optional | Uvicorn worker count (default `1`). Set `> 1` **only** with PostgreSQL + Redis enabled (`SQLite` + in-memory ThreadPool/rate-limiter require single-worker local mode). |
| `NEXT_PUBLIC_API_URL` | Optional | Public origin of the FastAPI backend when the browser calls the API directly instead of Next.js `/api/*` rewrites. |
| `BACKEND_URL` | Yes (Container) | Internal or upstream backend URL used by Next.js `rewrites()` in `next.config.ts` (e.g. `http://api:8000` in Docker Compose). |

---

## 2. Docker Compose Stack

```bash
cp .env.example .env
# Add OPENAI_API_KEY, GROQ_API_KEY, or LLM_API_KEY + LLM_BASE_URL in .env
docker compose up -d --build
docker compose exec api alembic upgrade head
```

`docker-compose.yml` provisions:
- **`postgres`** (`pgvector/pgvector:pg16`): Relational storage, HNSW dense vector indexes, GIN full-text search, and knowledge graph tables.
- **`redis`** (`redis:7-alpine`): RQ background job queue, SSE pub/sub progress events, and atomic distributed sliding-window rate limits.
- **`api`** (`backend/Dockerfile`): FastAPI service with `tesseract-ocr`, `libreoffice-writer`, and pre-warmed `BAAI/bge-small-en-v1.5` ONNX embeddings, checked via `GET /api/health`.
- **`worker`** (`backend/Dockerfile`, `python -m worker`): Background RQ worker sharing `app_uploads` and `app_data` volumes with `api`.
- **`web`** (`Dockerfile`): Production Next.js 16 server on port `3000`.

### Persistent Storage Requirements
- Both `api` and `worker` require shared read/write access to `UPLOAD_DIR` (`/app/uploads` in Compose) so uploaded files remain accessible for background ingestion, failed-job retries, and PDF viewer rendering.

---

## 3. BYOK (Bring Your Own Key) Security & Operations

- **Storage boundary**: User-supplied OpenAI/Groq keys are stored solely in browser `localStorage` (`veridocs_user_api_key`).
- **Transport**: Keys are sent per-request via the primary `X-LLM-API-Key` header (the backend also accepts `X-OpenAI-Key` as a supported alias, along with optional `X-LLM-Base-Url` and `X-LLM-Model` overrides) on query endpoints (`POST /api/query`, `POST /api/query/stream`) — never persisted to PostgreSQL, SQLite, Redis, or server disk, and never written to structured application logs.
- **Rate-limit bypass behavior**: Query requests carrying `X-LLM-API-Key` (or `X-OpenAI-Key`) bypass the shared IP query rate limiter quota (`RATE_LIMIT_QUERY_PER_HOUR`).
- **Production checklist**:
  - Terminate TLS (`https://`) at your reverse proxy before exposing Veridocs outside localhost so `X-LLM-API-Key` and `X-OpenAI-Key` headers are encrypted in transit.
  - Ensure reverse-proxy access logs do **not** log `X-LLM-API-Key` or `X-OpenAI-Key` headers.
  - Configure server default LLM keys (`LLM_API_KEY` / `GROQ_API_KEY`) with spending caps when running shared demos.
