"""
Document status, SSE progress events, and session management routes for Veridocs.
Aggregates modular upload, enrichment, and report sub-routers.
"""

from fastapi import APIRouter, HTTPException

from api import enrichment, reports, uploads
from api.uploads import generate_suggested_questions, generate_suggested_questions_async
from core import database
from core.config import get_settings
from core.path_security import (
    PathSecurityError,
    resolve_session_upload_path,
    sanitize_filename,
    validate_session_id,
)
from core.queue_service import subscribe_status_events
from core.sse import format_sse, sse_response
from models.schemas import SessionInfo
from services.pdf_processor import safe_delete_file

router = APIRouter(tags=["documents"])


@router.get("/api/documents/{document_id}/status")
async def get_document_status(document_id: str):
    """GET /api/documents/{document_id}/status: Retrieve current processing status and metadata."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    return {
        "document_id": doc["id"],
        "session_id": doc["session_id"],
        "filename": doc["filename"],
        "status": doc["status"],
        "page_count": doc["page_count"],
        "doc_type": doc["doc_type"],
        "error": doc["error"],
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


@router.get("/api/documents/{document_id}/events")
async def stream_document_events(document_id: str):
    """
    GET /api/documents/{document_id}/events: SSE stream of live progress events for document ingestion:
    queued -> parsing -> ocr -> chunking -> embedding -> ready | failed.
    """
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    def event_stream():
        for event in subscribe_status_events(document_id):
            yield format_sse(event, event="status")
            if event.get("status") in ("ready", "failed"):
                yield format_sse(event, event="done")
                break

    return sse_response(event_stream())


@router.get("/api/sessions/{session_id}", response_model=SessionInfo)
async def get_session_info(session_id: str):
    """GET /api/sessions/{session_id}: Retrieve session details and document list."""
    session = database.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    return SessionInfo(
        session_id=session["session_id"],
        created_at=session["created_at"],
        file_names=session["file_names"],
        chunk_count=session["chunk_count"],
        suggested_questions=session.get("suggested_questions", []),
        documents=session.get("documents", []),
    )


@router.get("/api/sessions/{session_id}/suggestions")
async def get_session_suggestions_endpoint(session_id: str):
    """GET /api/sessions/{session_id}/suggestions: Retrieve suggested questions for the active session."""
    session = database.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"suggestions": session.get("suggested_questions", [])}


@router.delete("/api/sessions/{session_id}")
async def delete_session_endpoint(session_id: str):
    """DELETE /api/sessions/{session_id}: Delete an active session and purge its files and DB records."""
    settings = get_settings()
    try:
        valid_sid = validate_session_id(session_id)
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    session = database.get_session(valid_sid)
    if session:
        for fname in session["file_names"]:
            try:
                safe_path = resolve_session_upload_path(settings.UPLOAD_DIR, valid_sid, fname)
                safe_delete_file(safe_path)
            except PathSecurityError:
                continue
    database.delete_session(valid_sid)
    return {"status": "ok", "message": "Session deleted."}


@router.delete("/api/sessions/{session_id}/documents/{document_name}")
async def delete_document_endpoint(session_id: str, document_name: str):
    """DELETE /api/sessions/{session_id}/documents/{document_name}: Delete a single document from session."""
    settings = get_settings()
    try:
        valid_sid = validate_session_id(session_id)
        safe_doc_name = sanitize_filename(document_name)
        safe_path = resolve_session_upload_path(settings.UPLOAD_DIR, valid_sid, safe_doc_name)
    except PathSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    safe_delete_file(safe_path)
    database.delete_document(valid_sid, safe_doc_name)
    return {"status": "ok", "removed_document": safe_doc_name}


# Aggregate modular document sub-routers (preserving single registration in main.py)
router.include_router(uploads.router)
router.include_router(enrichment.router)
router.include_router(reports.router)

__all__ = [
    "router",
    "generate_suggested_questions",
    "generate_suggested_questions_async",
]
