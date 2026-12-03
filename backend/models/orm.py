"""
SQLAlchemy 2.x declarative models for Veridocs.
Includes Document, Page, Chunk, Table, Session, and Message entities.
Supports pgvector vector(384) on PostgreSQL with SQLite fallback.
"""

import time
import uuid
from typing import Any, Dict, List, Optional
from sqlalchemy import (
    String,
    Integer,
    Float,
    Boolean,
    Text,
    ForeignKey,
    Index,
    JSON,
    LargeBinary,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# Attempt to load pgvector's SQLAlchemy Vector type
Vector: Optional[Any] = None
try:
    from pgvector.sqlalchemy import Vector as _PgVector

    Vector = _PgVector
    HAS_PGVECTOR = True
except ImportError:
    HAS_PGVECTOR = False


def generate_uuid() -> str:
    return str(uuid.uuid4())


def _embedding_column_type() -> Any:
    if HAS_PGVECTOR and Vector is not None:
        return Vector(384)
    return LargeBinary


class Document(Base):
    """Uploaded or ingested document metadata."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False, default="application/pdf")
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="queued", index=True
    )  # queued, parsing, ocr, chunking, embedding, ready, failed
    page_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    doc_type: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )  # invoice, contract, research_paper, resume, other
    doc_type_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)
    updated_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time, onupdate=time.time)

    # Relationships
    pages: Mapped[List["Page"]] = relationship(
        "Page", back_populates="document", cascade="all, delete-orphan", order_by="Page.page_number"
    )
    chunks: Mapped[List["Chunk"]] = relationship(
        "Chunk", back_populates="document", cascade="all, delete-orphan", order_by="Chunk.chunk_index"
    )
    tables: Mapped[List["Table"]] = relationship(
        "Table", back_populates="document", cascade="all, delete-orphan", order_by="Table.page_number"
    )
    vision_pages: Mapped[List["PageVision"]] = relationship(
        "PageVision", back_populates="document", cascade="all, delete-orphan", order_by="PageVision.page_number"
    )
    entities: Mapped[List["Entity"]] = relationship("Entity", back_populates="document", cascade="all, delete-orphan")
    extractions: Mapped[List["Extraction"]] = relationship(
        "Extraction", back_populates="document", cascade="all, delete-orphan"
    )
    clauses: Mapped[List["Clause"]] = relationship(
        "Clause", back_populates="document", cascade="all, delete-orphan", order_by="Clause.clause_index"
    )
    flags: Mapped[List["Flag"]] = relationship("Flag", back_populates="document", cascade="all, delete-orphan")
    summary: Mapped[Optional["DocumentSummary"]] = relationship(
        "DocumentSummary", back_populates="document", uselist=False, cascade="all, delete-orphan"
    )
    report: Mapped[Optional["DocumentReport"]] = relationship(
        "DocumentReport", back_populates="document", uselist=False, cascade="all, delete-orphan"
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "filename": self.filename,
            "mime_type": self.mime_type,
            "status": self.status,
            "page_count": self.page_count,
            "doc_type": self.doc_type,
            "doc_type_confidence": self.doc_type_confidence,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class Page(Base):
    """Per-page extracted text, OCR metadata, and structural flags."""

    __tablename__ = "pages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    extraction_method: Mapped[str] = mapped_column(String(50), nullable=False, default="text_layer")  # text_layer | ocr
    ocr_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    has_figures: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)
    has_tables: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)
    has_signature_block: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)

    document: Mapped["Document"] = relationship("Document", back_populates="pages")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "page_number": self.page_number,
            "text": self.text,
            "extraction_method": self.extraction_method,
            "ocr_confidence": self.ocr_confidence,
            "has_figures": self.has_figures,
            "has_tables": self.has_tables,
            "has_signature_block": self.has_signature_block,
        }


class Chunk(Base):
    """Passage or table chunk with vector embedding and metadata."""

    __tablename__ = "chunks"
    __table_args__ = (Index("ix_chunks_session_filename", "session_id", "filename"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False, default="document", index=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_type: Mapped[str] = mapped_column(String(50), nullable=False, default="text")  # text | table
    section_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)

    # Vector column: pgvector Vector(384) on Postgres; fallback to LargeBinary/Text for SQLite
    embedding: Mapped[Any] = mapped_column(_embedding_column_type(), nullable=True)

    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column("metadata", JSON, nullable=True)

    document: Mapped[Optional["Document"]] = relationship("Document", back_populates="chunks")

    def to_dict(self) -> Dict[str, Any]:
        meta: Dict[str, Any] = self.metadata_json or {}
        return {
            "id": self.id,
            "document_id": self.document_id,
            "session_id": self.session_id,
            "source_file": self.filename,
            "filename": self.filename,
            "page": self.page_number,
            "page_number": self.page_number,
            "chunk_index": self.chunk_index,
            "text": self.content,
            "content": self.content,
            "chunk_type": self.chunk_type,
            "section_path": self.section_path or meta.get("section_path"),
            "metadata": meta,
        }


class Table(Base):
    """Extracted table representation in Markdown and structured JSON."""

    __tablename__ = "tables"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
    table_json: Mapped[Dict[str, Any]] = mapped_column("json", JSON, nullable=False)
    bbox: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    document: Mapped["Document"] = relationship("Document", back_populates="tables")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "page_number": self.page_number,
            "markdown": self.markdown,
            "json": self.table_json,
            "bbox": self.bbox,
        }


class SessionModel(Base):
    """Conversational workspace session matching current system."""

    __tablename__ = "sessions"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)
    file_names: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)
    suggested_questions: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list)


class MessageModel(Base):
    """Persistent chat messages and verified citation logs."""

    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("sessions.session_id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    sources: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    citation_check: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    timestamp: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)


class PageVision(Base):
    """Multimodal vision analysis results per page."""

    __tablename__ = "page_vision"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    image_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    json_data: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)  # figures, signatures, layout_notes
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    cost_tokens: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="vision_pages")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "page_number": self.page_number,
            "image_hash": self.image_hash,
            "figures": self.json_data.get("figures", []),
            "signatures": self.json_data.get("signatures", []),
            "layout_notes": self.json_data.get("layout_notes", ""),
            "model": self.model,
            "cost_tokens": self.cost_tokens,
            "created_at": self.created_at,
        }


class Entity(Base):
    """Extracted named entity with offsets and normalization."""

    __tablename__ = "entities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chunk_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    label: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )  # person, organization, date, money, location, etc.
    text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    start_offset: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    end_offset: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    score: Mapped[Optional[float]] = mapped_column(Float, default=1.0)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="entities")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "page_number": self.page_number,
            "chunk_id": self.chunk_id,
            "label": self.label,
            "text": self.text,
            "normalized": self.normalized,
            "start_offset": self.start_offset,
            "end_offset": self.end_offset,
            "score": self.score,
            "created_at": self.created_at,
        }


class Extraction(Base):
    """Schema-based structured document extraction with evidence verification."""

    __tablename__ = "extractions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    schema_type: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # invoice, contract, research_paper, resume, other
    json_data: Mapped[Dict[str, Any]] = mapped_column(
        JSON, nullable=False
    )  # structured fields with value, page, quote, confidence, verified
    verified_ratio: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    user_edits: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSON, nullable=True
    )  # Separate storage for user manual overrides
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)
    updated_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time, onupdate=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="extractions")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "schema_type": self.schema_type,
            "fields": self.json_data,
            "verified_ratio": self.verified_ratio,
            "user_edits": self.user_edits or {},
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class Clause(Base):
    """Segmented contract clause with numbering, heading, text, and vector embedding."""

    __tablename__ = "clauses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clause_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    heading: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    embedding: Mapped[Any] = mapped_column(_embedding_column_type(), nullable=True)

    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="clauses")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "clause_index": self.clause_index,
            "number": self.number,
            "heading": self.heading,
            "text": self.text,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "created_at": self.created_at,
        }


class Comparison(Base):
    """Pairwise contract comparison record with aligned clauses, redlines, and risk summaries."""

    __tablename__ = "comparisons"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    doc_a: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doc_b: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="queued"
    )  # queued, processing, ready, failed
    json_data: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        "json", JSON, nullable=True
    )  # { aligned_clauses: [...], diff_summary: {...} }
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "doc_a": self.doc_a,
            "doc_b": self.doc_b,
            "status": self.status,
            "data": self.json_data or {},
            "error": self.error,
            "created_at": self.created_at,
        }


class Flag(Base):
    """Rule-based anomaly indicator (heuristics for human review, not automated accusations)."""

    __tablename__ = "flags"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)  # low | medium | high
    message: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(
        JSON, nullable=True
    )  # [{ page: int, quote: str, details: str }]
    confidence: Mapped[Optional[float]] = mapped_column(Float, default=1.0)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="flags")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "rule_id": self.rule_id,
            "severity": self.severity,
            "message": self.message,
            "evidence": self.evidence or [],
            "confidence": self.confidence,
            "created_at": self.created_at,
        }


class GraphNode(Base):
    """Knowledge graph node representing an entity, document, or clause."""

    __tablename__ = "graph_nodes"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)  # Canonical ID, e.g. "org:acme_corp"
    label: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )  # Party, Organization, Person, Date, MoneyAmount, Clause, Document
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    aliases: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)
    properties: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    document_ids: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "name": self.name,
            "canonical_name": self.canonical_name,
            "aliases": self.aliases or [],
            "properties": self.properties or {},
            "document_ids": self.document_ids or [],
            "created_at": self.created_at,
        }


class GraphEdge(Base):
    """Knowledge graph directed edge with verified source quote and page citation."""

    __tablename__ = "graph_edges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    source_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    relation: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )  # PARTY_TO, PAYS, OWES, SIGNED_BY, EFFECTIVE_ON, REFERENCES, AMENDS, MENTIONED_IN
    document_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    page_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    quote: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    verified: Mapped[Optional[bool]] = mapped_column(Boolean, default=True)
    properties: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation": self.relation,
            "document_id": self.document_id,
            "page_number": self.page_number,
            "quote": self.quote,
            "verified": self.verified,
            "properties": self.properties or {},
            "created_at": self.created_at,
        }


class DocumentSummary(Base):
    """Cached map-reduce structured summary with NLI grounding scores."""

    __tablename__ = "document_summaries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="queued"
    )  # queued | processing | ready | failed
    summary_json: Mapped[Optional[Dict[str, Any]]] = mapped_column("summary", JSON, nullable=True)
    verification_json: Mapped[Optional[Dict[str, Any]]] = mapped_column("verification", JSON, nullable=True)
    grounding_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)
    updated_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time, onupdate=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="summary")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "status": self.status,
            "summary": self.summary_json,
            "verification": self.verification_json,
            "grounding_score": self.grounding_score,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class DocumentReport(Base):
    """Cached structured document intelligence report (findings, risks, recommendations)."""

    __tablename__ = "document_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    report_json: Mapped[Dict[str, Any]] = mapped_column("report", JSON, nullable=False)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time)
    updated_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time, onupdate=time.time)

    document: Mapped["Document"] = relationship("Document", back_populates="report")

    def to_dict(self) -> Dict[str, Any]:
        data = dict(self.report_json or {})
        data["document_id"] = self.document_id
        data["generated_at"] = self.updated_at or self.created_at
        return data


class QueryLog(Base):
    """Logged QA queries and verification scores for analytics."""

    __tablename__ = "query_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    retrieval_strategy: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    citation_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    total_claims: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    supported_claims: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    created_at: Mapped[Optional[float]] = mapped_column(Float, default=time.time, index=True)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "question": self.question,
            "retrieval_strategy": self.retrieval_strategy,
            "citation_score": self.citation_score,
            "total_claims": self.total_claims,
            "supported_claims": self.supported_claims,
            "created_at": self.created_at,
        }
