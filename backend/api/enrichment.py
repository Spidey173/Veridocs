"""
Document enrichment routes for Veridocs:
tables, vision analyses, named entities, structured field extractions, type overrides, and anomaly flags.
"""

import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException

from core import database

logger = logging.getLogger(__name__)
router = APIRouter(tags=["enrichment"])


@router.get("/api/documents/{document_id}/tables")
async def get_document_extracted_tables(document_id: str):
    """GET /api/documents/{document_id}/tables: Return all extracted tables for a document."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    tables = database.get_document_tables(document_id)
    return {
        "document_id": document_id,
        "filename": doc["filename"],
        "tables": tables,
    }


@router.get("/api/documents/{document_id}/vision")
async def get_document_vision(document_id: str):
    """GET /api/documents/{document_id}/vision: Retrieve multimodal vision analyses for flagged pages."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    vision_records = database.get_page_vision(document_id)
    return {
        "document_id": document_id,
        "filename": doc["filename"],
        "pages": vision_records,
    }


@router.get("/api/documents/{document_id}/entities")
async def get_document_entities(document_id: str, label: Optional[str] = None):
    """GET /api/documents/{document_id}/entities: Retrieve normalized entities extracted from a document."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    entities = database.get_entities(document_id, label=label)
    return {
        "document_id": document_id,
        "filename": doc["filename"],
        "entities": entities,
    }


@router.get("/api/documents/{document_id}/extraction")
async def get_document_extraction(document_id: str):
    """GET /api/documents/{document_id}/extraction: Retrieve structured schema extraction and field evidence."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    ext = database.get_extraction(document_id)
    if not ext:
        return {
            "document_id": document_id,
            "filename": doc["filename"],
            "schema_type": doc.get("doc_type") or "other",
            "fields": {},
            "verified_ratio": 0.0,
            "user_edits": {},
        }

    return {
        "document_id": document_id,
        "filename": doc["filename"],
        "schema_type": ext.get("schema_type") or doc.get("doc_type") or "other",
        "fields": ext.get("fields", {}),
        "verified_ratio": ext.get("verified_ratio", 0.0),
        "user_edits": ext.get("user_edits", {}),
    }


@router.put("/api/documents/{document_id}/extraction")
async def update_document_extraction(document_id: str, payload: Dict[str, Any] = Body(...)):
    """PUT /api/documents/{document_id}/extraction: Save manual user edits on extracted fields."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    user_edits = payload.get("user_edits") or payload
    updated = database.update_extraction_user_edits(document_id, user_edits)
    if not updated:
        updated = database.save_extraction(
            document_id=document_id,
            schema_type=doc.get("doc_type") or "other",
            json_data={},
            verified_ratio=0.0,
            user_edits=user_edits,
        )

    return {
        "document_id": document_id,
        "status": "updated",
        "user_edits": updated.get("user_edits", {}),
    }


@router.patch("/api/documents/{document_id}/type")
async def override_document_type(document_id: str, payload: Dict[str, Any] = Body(...)):
    """PATCH /api/documents/{document_id}/type: Override document type and re-run extraction + graph."""
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    new_type = payload.get("doc_type", "").lower().strip()
    if not new_type:
        raise HTTPException(status_code=400, detail="Missing 'doc_type' in payload.")

    database.update_document_classification(document_id, doc_type=new_type, confidence=1.0)

    def _reextract_and_rebuild() -> Optional[Dict[str, Any]]:
        from models.orm import Page
        from services.extraction.extractor import SchemaExtractor
        from services.graph.builder import KnowledgeGraphBuilder

        with database.get_db() as db:
            page_rows = db.query(Page).filter(Page.document_id == document_id).order_by(Page.page_number).all()
            pages_payload = [{"page_number": p.page_number, "text": p.text or ""} for p in page_rows]

        if not pages_payload:
            return None

        tables = database.get_document_tables(document_id)
        ext_res = SchemaExtractor().extract(
            document_id=document_id, doc_type=new_type, pages=pages_payload, tables=tables
        )
        database.save_extraction(
            document_id=document_id,
            schema_type=new_type,
            json_data=ext_res.get("fields", {}),
            verified_ratio=ext_res.get("verified_ratio", 0.0),
            user_edits={},
        )
        with database.get_db() as db:
            KnowledgeGraphBuilder(db).build_for_document(document_id)
        return {
            "document_id": document_id,
            "filename": doc["filename"],
            "schema_type": new_type,
            "fields": ext_res.get("fields", {}),
            "verified_ratio": ext_res.get("verified_ratio", 0.0),
            "user_edits": {},
        }

    updated_extraction = None
    try:
        updated_extraction = await asyncio.to_thread(_reextract_and_rebuild)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning(f"Re-extraction after type override failed for {document_id}: {e}")

    return {
        "document_id": document_id,
        "doc_type": new_type,
        "message": f"Document classified type overridden to '{new_type}'.",
        "extraction": updated_extraction,
    }


@router.get("/api/documents/{document_id}/flags")
async def get_document_flags_endpoint(document_id: str):
    """
    GET /api/documents/{document_id}/flags:
    Retrieve rule-based anomaly flags for human reviewer auditing.
    """
    doc = database.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    with database.get_db() as db:
        from services.flags.checker import FlagCheckerService

        checker = FlagCheckerService(db)
        data = checker.get_flags(document_id)
        if data.get("total_flags", 0) == 0:
            checker.run_all_checks(document_id)
            data = checker.get_flags(document_id)

    return {
        "document_id": document_id,
        "filename": doc["filename"],
        **data,
    }
