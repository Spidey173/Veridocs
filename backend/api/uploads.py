"""
Document upload, validation, retry, and file-serving routes for Veridocs.
"""

import asyncio
import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from core import database
from core.config import get_settings
from core.path_security import (
    PathSecurityError,
    resolve_session_upload_path,
    resolve_upload_path,
    sanitize_filename,
    validate_session_id,
)
from core.queue_service import enqueue_task
from core.rate_limiter import check_rate_limit, get_client_ip
from models.schemas import UploadResponse
from services.ingestion.pipeline import (
    build_document_chunks,
    embed_and_persist_chunks,
    extract_pages_and_tables,
    persist_pages_and_tables,
    save_validated_upload,
    validate_upload_format,
)
from services.ingestion.router import validate_and_detect_file_type
from services.pdf_processor import extract_text_from_file, safe_delete_file
from services.tasks import process_document_pipeline, run_document_enrichment

logger = logging.getLogger(__name__)
router = APIRouter(tags=["uploads"])

_DEFAULT_SUGGESTED_QUESTIONS = [
    "Summarize this document",
    "What are the key points?",
    "What are the main requirements and dates?",
]


def _build_suggestions_prompt(chunks: List[dict]) -> str:
    sample_text = "\n\n".join([c.get("text", c.get("content", ""))[:350] for c in chunks[:3]])
    return (
        "Based on the following excerpts from an uploaded document, generate exactly 3 short, relevant questions "
        "a user would ask about this document.\n"
        "Output ONLY the 3 questions, one per line. Do not number them or include bullets.\n\n"
        f"EXCERPTS:\n{sample_text}"
    )


def _parse_suggested_questions_output(raw: str) -> List[str]:
    lines = [
        line.strip().lstrip("0123456789.-*•) ") for line in raw.strip().split("\n") if line.strip() and "?" in line
    ]
    if len(lines) >= 3:
        return lines[:3]
    return lines


def generate_suggested_questions(document_name: str, chunks: List[dict]) -> List[str]:
    """Generate 3 relevant suggested questions based on the document type and content (sync)."""
    if "sample_agreement" in document_name.lower():
        return [
            "What are the payment terms in this agreement?",
            "What is the limitation of liability and uptime SLA?",
            "What data protection and encryption standards are required?",
        ]

    settings = get_settings()
    if settings.is_llm_configured() and chunks:
        try:
            from services.llm_service import get_llm_service

            llm = get_llm_service()
            if llm.client:
                prompt = _build_suggestions_prompt(chunks)
                response = llm.client.chat.completions.create(
                    model=llm.model,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=120,
                    temperature=0.2,
                )
                lines = _parse_suggested_questions_output(response.choices[0].message.content or "")
                if lines:
                    return lines
        except Exception as e:
            logger.warning(f"Could not generate dynamic suggestions via LLM: {e}")

    return list(_DEFAULT_SUGGESTED_QUESTIONS)


async def generate_suggested_questions_async(document_name: str, chunks: List[dict]) -> List[str]:
    """Generate 3 relevant suggested questions asynchronously without blocking the event loop."""
    if "sample_agreement" in document_name.lower():
        return [
            "What are the payment terms in this agreement?",
            "What is the limitation of liability and uptime SLA?",
            "What data protection and encryption standards are required?",
        ]

    settings = get_settings()
    if settings.is_llm_configured() and chunks:
        try:
            from services.llm_service import get_llm_service

            llm = get_llm_service()
            prompt = _build_suggestions_prompt(chunks)
            if llm.async_client is not None:
                response = await asyncio.wait_for(
                    llm.async_client.chat.completions.create(
                        model=llm.model,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=120,
                        temperature=0.2,
                    ),
                    timeout=12.0,
                )
                lines = _parse_suggested_questions_output(response.choices[0].message.content or "")
                if lines:
                    return lines
            elif llm.client is not None:
                return await asyncio.to_thread(generate_suggested_questions, document_name, chunks)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"Could not generate dynamic suggestions via async LLM: {e}")

    return list(_DEFAULT_SUGGESTED_QUESTIONS)


@router.post("/api/documents/upload")
async def upload_document_async(
    request: Request,
    file: UploadFile = File(...),
    session_id: Optional[str] = Form(None),
):
    """
    POST /api/documents/upload: Stores file, creates Document record with status='queued',
    enqueues background task, and returns immediately with document_id and status.
    """
    settings = get_settings()
    client_ip = get_client_ip(request)
    limit_err = check_rate_limit(client_ip, action="upload")
    if limit_err:
        raise HTTPException(status_code=429, detail=limit_err)

    try:
        filename = sanitize_filename(file.filename or "uploaded_document.pdf")
        sid = validate_session_id(session_id) if session_id is not None else str(uuid.uuid4())
        validate_upload_format(filename)
        resolve_session_upload_path(settings.UPLOAD_DIR, sid, filename)
    except (PathSecurityError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    doc_record = database.create_document(
        filename=filename,
        mime_type=file.content_type or "application/octet-stream",
        session_id=sid,
        status="queued",
    )
    doc_id = doc_record["id"]

    try:
        save_path, _total_read, file_too_large = await save_validated_upload(
            file=file,
            session_id=sid,
            filename=filename,
        )

        if file_too_large:
            database.update_document_status(doc_id, status="failed", error="File size exceeds limit")
            raise HTTPException(status_code=400, detail=f"File exceeds maximum size of {settings.MAX_FILE_SIZE_MB}MB.")

        try:
            await asyncio.to_thread(validate_and_detect_file_type, save_path)
        except ValueError as exc:
            safe_delete_file(save_path)
            database.update_document_status(doc_id, status="failed", error=str(exc))
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        enqueue_task(process_document_pipeline, doc_id, str(save_path), sid)

        return {
            "document_id": doc_id,
            "session_id": sid,
            "filename": filename,
            "status": "queued",
            "message": "Document accepted and queued for background ingestion.",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error handling upload for {filename}: {e}", exc_info=True)
        database.update_document_status(doc_id, status="failed", error="Internal upload error")
        raise HTTPException(status_code=500, detail="Failed to queue document for processing.") from e


@router.post("/api/documents/{document_id}/retry")
async def retry_document_processing(document_id: str):
    """POST /api/documents/{document_id}/retry: Retry processing for a failed document."""
    settings = get_settings()
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    try:
        file_path = resolve_session_upload_path(settings.UPLOAD_DIR, doc["session_id"], doc["filename"])
        if not file_path.exists():
            file_path = resolve_upload_path(settings.UPLOAD_DIR, doc["filename"])
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Document file not found on server disk for retry.")

    database.update_document_status(document_id, status="queued", error=None)
    enqueue_task(process_document_pipeline, document_id, str(file_path), doc["session_id"])

    return {
        "document_id": document_id,
        "status": "queued",
        "message": "Document re-queued for processing.",
    }


@router.post("/api/upload", response_model=UploadResponse)
async def upload_documents(
    request: Request,
    files: List[UploadFile] = File(...),
    session_id: Optional[str] = Form(None),
):
    """POST /api/upload: Synchronous batch upload for immediate document indexing."""
    settings = get_settings()

    client_ip = get_client_ip(request)
    limit_err = check_rate_limit(client_ip, action="upload")
    if limit_err:
        raise HTTPException(status_code=429, detail=limit_err)

    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    try:
        sid = validate_session_id(session_id) if session_id is not None else str(uuid.uuid4())
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    all_chunks: List[Dict[str, Any]] = []
    processed_files = 0
    failed_files: List[str] = []
    doc_metadata: List[Dict[str, Any]] = []
    saved_file_names: List[str] = []

    for file in files:
        raw_filename = file.filename or "unknown.pdf"
        try:
            filename = sanitize_filename(raw_filename)
            validate_upload_format(filename)
            resolve_session_upload_path(settings.UPLOAD_DIR, sid, filename)
        except (PathSecurityError, ValueError) as exc:
            failed_files.append(f"{raw_filename} ({exc})")
            continue

        try:
            save_path, total_read, file_too_large = await save_validated_upload(
                file=file,
                session_id=sid,
                filename=filename,
            )

            if file_too_large:
                failed_files.append(f"{filename} (exceeds {settings.MAX_FILE_SIZE_MB}MB limit)")
                continue

            doc_record = database.create_document(
                filename=filename,
                mime_type=file.content_type or "application/octet-stream",
                session_id=sid,
                status="parsing",
            )
            doc_id = doc_record["id"]

            pages, tables_to_save, pdf_metadata = await asyncio.to_thread(
                extract_pages_and_tables, save_path, filename=filename
            )
            if not pages:
                failed_files.append(f"{filename} (no extractable text)")
                safe_delete_file(save_path)
                database.update_document_status(doc_id, status="failed", error="No extractable text")
                continue

            if len(pages) > settings.MAX_PDF_PAGES:
                failed_files.append(f"{filename} (exceeds {settings.MAX_PDF_PAGES} page limit; has {len(pages)} pages)")
                safe_delete_file(save_path)
                database.update_document_status(doc_id, status="failed", error="Exceeds page limit")
                continue

            await asyncio.to_thread(persist_pages_and_tables, doc_id, pages, tables_to_save)
            chunks = build_document_chunks(document_id=doc_id, filename=filename, pages_data=pages)

            if chunks:
                doc_type, _doc_conf = await asyncio.to_thread(
                    run_document_enrichment,
                    document_id=doc_id,
                    pages_data=pages,
                    chunks=chunks,
                    filename=filename,
                    pdf_metadata=pdf_metadata,
                    tables_data=tables_to_save,
                )
                all_chunks.extend(chunks)
                processed_files += 1
                saved_file_names.append(filename)
                doc_metadata.append(
                    {
                        "filename": filename,
                        "file_size_bytes": total_read,
                        "num_pages": len(pages),
                        "document_id": doc_id,
                        "doc_type": doc_type,
                        "status": "ready",
                    }
                )
                database.update_document_status(doc_id, status="ready", page_count=len(pages))
            else:
                failed_files.append(f"{filename} (chunking produced no text)")
                safe_delete_file(save_path)
                database.update_document_status(doc_id, status="failed", error="Chunking produced no text")

        except Exception as e:
            logger.error(f"Error processing {filename}: {e}", exc_info=True)
            failed_files.append(f"{filename}: {str(e)}")

    if not all_chunks:
        error_msg = "No files could be processed. "
        if failed_files:
            error_msg += "; ".join(failed_files)
        raise HTTPException(status_code=400, detail=error_msg)

    try:
        await asyncio.to_thread(embed_and_persist_chunks, sid, all_chunks)
        suggestions = await generate_suggested_questions_async(saved_file_names[0], all_chunks)
        database.save_session(sid, saved_file_names, suggested_questions=suggestions)

    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error(f"Failed to generate embeddings or persist session: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to compute embeddings for documents.") from e

    return UploadResponse(
        session_id=sid,
        chunk_count=len(all_chunks),
        processed_files=processed_files,
        failed_files=failed_files,
        message=f"Successfully indexed {processed_files} document(s).",
        suggested_questions=suggestions,
        document_metadata=doc_metadata,
    )


@router.get("/api/documents/{session_id}/pdf")
async def get_document_pdf(session_id: str, document_name: str):
    """GET /api/documents/{session_id}/pdf: Serve the raw or converted PDF file for in-browser PDF.js rendering."""
    settings = get_settings()
    try:
        valid_sid = validate_session_id(session_id)
        safe_doc_name = sanitize_filename(document_name)
        target = resolve_session_upload_path(settings.UPLOAD_DIR, valid_sid, safe_doc_name)
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not target.exists() or not target.is_file():
        try:
            target_direct = resolve_upload_path(settings.UPLOAD_DIR, safe_doc_name)
        except PathSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if target_direct.exists() and target_direct.is_file():
            target = target_direct
        else:
            raise HTTPException(status_code=404, detail="Document file not found.")

    if target.suffix.lower() in (".png", ".jpg", ".jpeg", ".tiff", ".tif", ".docx", ".doc"):
        try:
            converted_pdf = resolve_upload_path(settings.UPLOAD_DIR, f"{target.stem}_converted.pdf")
        except PathSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if converted_pdf.exists() and converted_pdf.is_file():
            target = converted_pdf
        elif target.suffix.lower() in (".docx", ".doc"):
            raise HTTPException(
                status_code=404, detail="Converted PDF preview is unavailable for this Word document; use text viewer."
            )

    return FileResponse(
        path=str(target),
        media_type="application/pdf" if target.suffix.lower() == ".pdf" else "text/plain",
        filename=safe_doc_name,
    )


@router.get("/api/documents/{session_id}/text")
async def get_document_text_pages(session_id: str, document_name: str):
    """GET /api/documents/{session_id}/text: Serve extracted page text for fallback text viewer."""
    from models.orm import Document as DbDocument

    settings = get_settings()
    try:
        valid_sid = validate_session_id(session_id)
        safe_doc_name = sanitize_filename(document_name)
        target_session = resolve_session_upload_path(settings.UPLOAD_DIR, valid_sid, safe_doc_name)
        target_direct = resolve_upload_path(settings.UPLOAD_DIR, safe_doc_name)
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pages_out: List[Dict[str, Any]] = []
    with database.get_db() as db:
        doc = (
            db.query(DbDocument)
            .filter(DbDocument.session_id == valid_sid, DbDocument.filename == safe_doc_name)
            .first()
        )
        if not doc:
            doc = db.query(DbDocument).filter(DbDocument.filename == safe_doc_name).first()
        if doc:
            pages_out = database.get_document_pages(doc.id)

    if not pages_out:
        target = target_session if target_session.exists() else target_direct
        if target.exists() and target.is_file():
            pages_out = await asyncio.to_thread(extract_text_from_file, target, filename=safe_doc_name)

    if not pages_out:
        raise HTTPException(status_code=404, detail="Document text pages not found.")

    return {
        "session_id": valid_sid,
        "document_name": safe_doc_name,
        "viewer_mode": "text",
        "pages": [
            {
                "page_number": p.get("page_number") or p.get("page", 1),
                "text": p.get("text", ""),
            }
            for p in pages_out
        ],
    }
