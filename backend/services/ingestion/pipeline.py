"""
Shared document ingestion pipeline helpers used by both synchronous batch uploads
(backend/api/uploads.py) and asynchronous background processing (backend/services/tasks.py).
"""

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import database
from core.config import get_model_registry, get_settings
from core.path_security import resolve_session_upload_path
from services.ingestion.docx_backend import find_libreoffice_bin
from services.ingestion.router import parse_document
from services.pdf_processor import chunk_text, safe_delete_file, save_upload_file_stream
from services.vision.classifier import classify_page_heuristics

logger = logging.getLogger(__name__)


def validate_upload_format(filename: str) -> str:
    """
    Validate file extension against ALLOWED_EXTENSIONS and check LibreOffice availability for legacy .doc files.
    Returns normalized lowercase extension or raises ValueError with a user-facing message.
    """
    settings = get_settings()
    ext = Path(filename).suffix.lower()

    if ext not in settings.ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported format '{ext}'. Supported formats: PDF, DOCX, DOC, PNG, JPG, JPEG, TIFF, TXT.")

    if ext == ".doc" and not find_libreoffice_bin():
        raise ValueError(
            "Legacy .doc files require LibreOffice headless conversion, which is not available on this server. "
            "Please convert to .docx or .pdf."
        )

    return ext


async def save_validated_upload(
    file: Any,
    session_id: str,
    filename: str,
    max_bytes: Optional[int] = None,
) -> Tuple[Path, int, bool]:
    """
    Validate upload path containment and stream-write an uploaded file to UPLOAD_DIR.
    Automatically deletes the partial file if it exceeds max_bytes.
    """
    settings = get_settings()
    limit_bytes = max_bytes if max_bytes is not None else settings.MAX_FILE_SIZE_MB * 1024 * 1024

    # Pre-validate target path within UPLOAD_DIR
    resolve_session_upload_path(settings.UPLOAD_DIR, session_id, filename)

    file_unique_id = f"{session_id}_{filename}"
    save_path, total_read, file_too_large = await save_upload_file_stream(
        file=file,
        max_bytes=limit_bytes,
        file_id=file_unique_id,
        ext="",
    )
    if file_too_large:
        safe_delete_file(save_path)
    return save_path, total_read, file_too_large


def extract_pages_and_tables(
    file_path: Path,
    filename: str,
    include_vision_heuristics: bool = False,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """
    Parse a document on disk and return normalized (pages_data, tables_data, metadata).
    """
    parsed = parse_document(file_path, filename=filename)
    pages_data: List[Dict[str, Any]] = []
    tables_data: List[Dict[str, Any]] = []

    for p in parsed.pages:
        has_fig = p.has_figures
        has_tbl = p.has_tables
        has_sig = False
        if include_vision_heuristics:
            flags = classify_page_heuristics(p.text, page_number=p.number, tables=p.tables)
            has_fig = has_fig or flags["has_figures"]
            has_tbl = has_tbl or flags["has_tables"]
            has_sig = flags["has_signature_block"]

        p_dict: Dict[str, Any] = {
            "page": p.number,
            "page_number": p.number,
            "text": p.text,
            "blocks": p.blocks,
            "extraction_method": p.extraction_method,
            "ocr_confidence": p.ocr_confidence,
            "has_figures": has_fig,
            "has_tables": has_tbl,
            "has_signature_block": has_sig,
            "tables": [t.model_dump() for t in p.tables],
        }
        pages_data.append(p_dict)

        for t in p.tables:
            tables_data.append(
                {
                    "page_number": t.page_number,
                    "markdown": t.markdown,
                    "json": t.json_data,
                    "bbox": t.bbox,
                }
            )

    return pages_data, tables_data, parsed.metadata


def persist_pages_and_tables(
    document_id: str,
    pages_data: List[Dict[str, Any]],
    tables_data: List[Dict[str, Any]],
) -> None:
    """Persist extracted pages and tables for a document."""
    database.save_document_pages(document_id, pages_data)
    if tables_data:
        database.save_document_tables(document_id, tables_data)


def build_document_chunks(
    document_id: str,
    filename: str,
    pages_data: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Chunk normalized pages using application chunking configuration."""
    settings = get_settings()
    return chunk_text(
        pages_data,
        chunk_size=settings.CHUNK_SIZE,
        chunk_overlap=settings.CHUNK_OVERLAP,
        document_name=filename,
        document_id=document_id,
    )


def embed_and_persist_chunks(
    session_id: str,
    chunks: List[Dict[str, Any]],
    document_id: Optional[str] = None,
    batch_size: int = 32,
) -> int:
    """Compute Fastembed vectors for chunks and persist them to the database."""
    reg = get_model_registry()
    chunk_texts = [c["text"] for c in chunks]
    embeddings = list(reg.embedding_model.embed(chunk_texts, batch_size=batch_size))
    database.save_chunks(session_id, chunks, embeddings, document_id=document_id)
    return len(chunks)
