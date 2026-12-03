"""
Veridocs — Document Intelligence & Verification Engine API.
Lightweight, fast, and real: local Fastembed ONNX embeddings, SQLite persistence,
OpenAI-compatible streaming QA, and honest citation checks.
"""

import sys
import shutil
import logging
from pathlib import Path
from typing import TypedDict
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Ensure backend directory is in sys.path so un-prefixed imports work
# regardless of invocation directory or entrypoint format
_backend_dir = str(Path(__file__).resolve().parent)
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

from core.config import get_settings, get_model_registry
from core import database
from services.pdf_processor import extract_text_from_file, chunk_text
from services.tasks import run_document_enrichment
from api import documents, query, system, comparisons, graph, analytics

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("veridocs")


def seed_demo_session_if_needed():
    """Ensure sample_agreement.pdf is indexed with document enrichment for instant showcase."""
    try:
        settings = get_settings()
        sample_path = Path(__file__).resolve().parent / "public" / "sample_agreement.pdf"
        if not sample_path.exists():
            sample_path = Path(__file__).resolve().parent.parent / "public" / "sample_agreement.pdf"
        if not sample_path.exists():
            sample_path = settings.UPLOAD_DIR / "sample_agreement.pdf"

        session = database.get_session("demo-session")
        has_chunks = bool(session and session["chunk_count"] > 0)
        has_docs = bool(session and session.get("documents"))

        if has_chunks:
            if not session.get("suggested_questions"):
                database.save_session(
                    "demo-session",
                    session["file_names"],
                    suggested_questions=[
                        "What are the payment terms in this agreement?",
                        "What is the limitation of liability and uptime SLA?",
                        "What data protection and encryption standards are required?",
                    ],
                )
            if has_docs or not sample_path.exists():
                return

        if sample_path.exists():
            logger.info("Indexing sample_agreement.pdf into demo-session...")
            doc_rec = database.create_document(
                filename="sample_agreement.pdf",
                mime_type="application/pdf",
                session_id="demo-session",
                status="parsing",
            )
            doc_id = doc_rec["id"]

            pages = extract_text_from_file(sample_path, filename="sample_agreement.pdf")
            database.save_document_pages(doc_id, pages)

            chunks = chunk_text(
                pages,
                chunk_size=settings.CHUNK_SIZE,
                chunk_overlap=settings.CHUNK_OVERLAP,
                document_name="sample_agreement.pdf",
                document_id=doc_id,
            )

            run_document_enrichment(
                document_id=doc_id,
                pages_data=pages,
                chunks=chunks,
                filename="sample_agreement.pdf",
            )
            database.update_document_status(doc_id, status="ready", page_count=len(pages))

            if not has_chunks:
                reg = get_model_registry()
                chunk_texts = [c["text"] for c in chunks]
                embeddings = list(reg.embedding_model.embed(chunk_texts))

                database.save_session(
                    "demo-session",
                    ["sample_agreement.pdf"],
                    suggested_questions=[
                        "What are the payment terms in this agreement?",
                        "What is the limitation of liability and uptime SLA?",
                        "What data protection and encryption standards are required?",
                    ],
                )
                database.save_chunks("demo-session", chunks, embeddings, document_id=doc_id)
            else:
                from models.orm import Chunk

                with database.get_db() as db:
                    db.query(Chunk).filter(
                        Chunk.session_id == "demo-session",
                        Chunk.document_id.is_(None),
                    ).update({"document_id": doc_id}, synchronize_session=False)

            dest = settings.UPLOAD_DIR / "demo-session_sample_agreement.pdf"
            if not dest.exists():
                shutil.copyfile(sample_path, dest)
            logger.info("Demo session seeded successfully.")
    except Exception as e:
        logger.warning(f"Could not seed demo session: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database schema, warm embedding model, and seed demo document on startup."""
    logger.info("Initializing Veridocs database...")
    database.init_db()
    database.cleanup_expired_sessions()
    seed_demo_session_if_needed()
    try:
        _ = get_model_registry().embedding_model
    except Exception as e:
        logger.warning(f"Embedding model pre-warm skipped: {e}")
    logger.info("Veridocs backend ready.")
    yield


settings = get_settings()

app = FastAPI(
    title="Veridocs API",
    version="0.2.0",
    description="Document Question Answering with real citations and grounding verification",
    lifespan=lifespan,
)


class CorsConfig(TypedDict):
    allow_origins: list[str]
    allow_credentials: bool


def build_cors_config(origins: list[str] | None) -> CorsConfig:
    """
    Build a standards-compliant CORS middleware configuration.
    Never combines wildcard origins ('*') with allow_credentials=True.
    Whitespace-only origin entries are discarded.
    """
    cleaned = [o.strip() for o in (origins or []) if isinstance(o, str) and o.strip()]
    if not cleaned:
        return {
            "allow_origins": ["*"],
            "allow_credentials": False,
        }
    has_wildcard = any(o == "*" for o in cleaned)
    return {
        "allow_origins": cleaned,
        "allow_credentials": not has_wildcard,
    }


# CORS middleware
_cors_cfg = build_cors_config(settings.CORS_ORIGINS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_cfg["allow_origins"],
    allow_credentials=_cors_cfg["allow_credentials"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount core routers
app.include_router(system.router)
app.include_router(documents.router)
app.include_router(query.router)
app.include_router(comparisons.router)
app.include_router(graph.router)
app.include_router(analytics.router)


@app.get("/")
async def root():
    return {
        "name": "Veridocs API",
        "version": "0.2.0",
        "status": "online",
        "docs_url": "/docs",
    }
