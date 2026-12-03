"""
Document summarization, intelligence report generation, and export routes for Veridocs.
"""

import asyncio
import logging
import time as _time
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import Response

from core import database
from core.queue_service import enqueue_task
from models.schemas import (
    DocumentReportResponse,
    DocumentSummaryResponse,
    StructuredSummaryPayload,
    SummaryRequest,
)
from services.tasks import process_summary_task

logger = logging.getLogger(__name__)
router = APIRouter(tags=["reports"])


@router.post("/api/documents/{document_id}/summary", response_model=DocumentSummaryResponse)
async def create_document_summary(
    document_id: str,
    force: bool = False,
    payload: Optional[SummaryRequest] = Body(default=None),
):
    """
    POST /api/documents/{document_id}/summary: Enqueues map-reduce structured summarization job
    (or returns cached ready summary unless force=True).
    """
    from models.orm import DocumentSummary

    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    should_force = force or (payload.force if payload else False)

    with database.get_db() as db:
        existing = db.query(DocumentSummary).filter(DocumentSummary.document_id == document_id).first()
        if existing and existing.status == "ready" and existing.summary_json and not should_force:
            return DocumentSummaryResponse(
                document_id=document_id,
                filename=doc["filename"],
                status=existing.status,
                summary=StructuredSummaryPayload(**existing.summary_json),
                verification=existing.verification_json,
                grounding_score=existing.grounding_score,
                error=existing.error,
                created_at=existing.created_at,
                updated_at=existing.updated_at,
            )

        if not existing:
            existing = DocumentSummary(
                document_id=document_id,
                status="queued",
                created_at=_time.time(),
                updated_at=_time.time(),
            )
            db.add(existing)
        else:
            existing.status = "queued"
            existing.error = None
            existing.updated_at = _time.time()
        db.commit()
        db.refresh(existing)
        snap = existing.to_dict()

    enqueue_task(process_summary_task, document_id)

    return DocumentSummaryResponse(
        document_id=document_id,
        filename=doc["filename"],
        status=snap["status"],
        summary=snap.get("summary"),
        verification=snap.get("verification"),
        grounding_score=snap.get("grounding_score"),
        error=snap.get("error"),
        created_at=snap.get("created_at"),
        updated_at=snap.get("updated_at"),
    )


@router.get("/api/documents/{document_id}/summary", response_model=DocumentSummaryResponse)
async def get_document_summary(document_id: str):
    """GET /api/documents/{document_id}/summary: Fetch cached summary status and result."""
    from models.orm import DocumentSummary

    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    with database.get_db() as db:
        existing = db.query(DocumentSummary).filter(DocumentSummary.document_id == document_id).first()
        if not existing:
            return DocumentSummaryResponse(
                document_id=document_id,
                filename=doc["filename"],
                status="not_generated",
            )
        return DocumentSummaryResponse(
            document_id=document_id,
            filename=doc["filename"],
            status=existing.status,
            summary=StructuredSummaryPayload(**existing.summary_json) if existing.summary_json else None,
            verification=existing.verification_json,
            grounding_score=existing.grounding_score,
            error=existing.error,
            created_at=existing.created_at,
            updated_at=existing.updated_at,
        )


@router.post("/api/documents/{document_id}/report", response_model=DocumentReportResponse)
async def generate_document_report(document_id: str):
    """
    POST /api/documents/{document_id}/report: Generates a comprehensive cited report from summary,
    entities/extraction, anomaly flags, and targeted risk retrieval.
    """
    from services.report_generator import DocumentReportService

    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    def _generate_sync() -> Dict[str, Any]:
        with database.get_db() as db:
            service = DocumentReportService(db)
            return service.generate_report(document_id)

    try:
        report = await asyncio.to_thread(_generate_sync)
        return DocumentReportResponse(**report)
    except asyncio.CancelledError:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve)) from ve
    except Exception as e:
        logger.exception(f"Report generation failed for {document_id}: {e}")
        raise HTTPException(status_code=500, detail="Report generation failed due to an internal error.") from e


@router.get("/api/documents/{document_id}/report", response_model=DocumentReportResponse)
async def get_document_report(document_id: str):
    """GET /api/documents/{document_id}/report: Fetch cached report if previously generated."""
    from models.orm import DocumentReport

    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    with database.get_db() as db:
        rep = db.query(DocumentReport).filter(DocumentReport.document_id == document_id).first()
        if not rep:
            raise HTTPException(status_code=404, detail="Report has not been generated yet.")
        return DocumentReportResponse(**rep.to_dict())


@router.get("/api/documents/{document_id}/report/export")
async def export_document_report(
    document_id: str,
    format: str = Query("md", pattern="^(md|pdf|docx)$"),
):
    """
    GET /api/documents/{document_id}/report/export?format=md|pdf|docx:
    Export the generated report as Markdown, PDF, or DOCX.
    """
    from models.orm import DocumentReport
    from services.report_generator import (
        DocumentReportService,
        export_report_to_docx,
        export_report_to_markdown,
        export_report_to_pdf,
    )

    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    def _load_or_generate_report() -> Dict[str, Any]:
        with database.get_db() as db:
            rep = db.query(DocumentReport).filter(DocumentReport.document_id == document_id).first()
            if rep and rep.report_json:
                return rep.to_dict()
            return DocumentReportService(db).generate_report(document_id)

    report_data = await asyncio.to_thread(_load_or_generate_report)

    stem = Path(doc["filename"]).stem or "document"
    safe_stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem)

    if format == "md":
        md_text = export_report_to_markdown(report_data)
        return Response(
            content=md_text.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}_report.md"'},
        )
    if format == "pdf":
        pdf_bytes = await asyncio.to_thread(export_report_to_pdf, report_data)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}_report.pdf"'},
        )
    docx_bytes = await asyncio.to_thread(export_report_to_docx, report_data)
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{safe_stem}_report.docx"'},
    )
