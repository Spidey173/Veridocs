"""
Regression test suite for security hardening and critical bug fixes:
1. Path traversal & session ID validation across upload, download, text, and delete paths.
2. Honest OCR behavior (no hardcoded fixture strings; real/mocked OCR support).
3. Contract comparison background task transition & SSE event streaming.
4. Asynchronous OpenAI streaming via AsyncOpenAI.
5. Async document upload original filename preservation (no session prefix leakage).
6. CORS fallback configuration (never wildcard + allow_credentials=True).
"""

import asyncio
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

import main
from core import config, database
from core.path_security import (
    PathSecurityError,
    resolve_session_upload_path,
    resolve_upload_path,
    validate_session_id,
)
from models.orm import Document, Comparison
from services.ingestion.pymupdf_backend import PyMuPDFBackend
from services.llm_service import LLMService
from services.pdf_processor import safe_delete_file
from services.tasks import process_comparison_task, process_document_pipeline

FIXTURES_DIR = Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures"


# ----------------------------------------------------------------------
# 1. Path Traversal & Session ID Security Tests
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    [
        "../../etc/passwd",
        "../secret.txt",
        "/etc/passwd",
        r"..\..\Windows\win.ini",
        r"C:\Windows\win.ini",
        r"subdir\file.pdf",
        "subdir/file.pdf",
        "",
        "   ",
        ".",
        "..",
        "evil\x00.pdf",
    ],
)
def test_resolve_upload_path_rejects_malicious_names(tmp_path: Path, bad_name: str):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(exist_ok=True)
    with pytest.raises(PathSecurityError):
        resolve_upload_path(upload_dir, bad_name)


@pytest.mark.parametrize(
    "good_name",
    [
        "contract.pdf",
        "Quarterly Report (2026).pdf",
        "invoice_123-final.docx",
        "scan.tiff",
    ],
)
def test_resolve_upload_path_accepts_valid_names(tmp_path: Path, good_name: str):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(exist_ok=True)
    resolved = resolve_upload_path(upload_dir, good_name)
    assert resolved.parent == upload_dir.resolve()
    assert resolved.name == good_name
    assert resolved.is_relative_to(upload_dir.resolve())


@pytest.mark.parametrize(
    "bad_sid",
    [
        "",
        "   ",
        "..",
        ".",
        "../escape",
        "sess/ion",
        r"sess\ion",
        "sess..ion",
        "sess\x00ion",
        "-leading-dash",
        ".leading-dot",
    ],
)
def test_validate_session_id_rejects_malicious_values(bad_sid: str):
    with pytest.raises(PathSecurityError):
        validate_session_id(bad_sid)


@pytest.mark.parametrize(
    "good_sid",
    [
        "demo-session",
        "550e8400-e29b-41d4-a716-446655440000",
        "session_123",
        "test.session-01",
    ],
)
def test_validate_session_id_accepts_legitimate_formats(good_sid: str):
    assert validate_session_id(good_sid) == good_sid


def test_resolve_upload_path_blocks_escaping_symlink(tmp_path: Path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(exist_ok=True)
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP SECRET")

    link_path = upload_dir / "sneaky.txt"
    try:
        os.symlink(outside_secret, link_path)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks not supported in this environment")

    with pytest.raises(PathSecurityError):
        resolve_upload_path(upload_dir, "sneaky.txt")


def test_safe_delete_file_never_deletes_outside_upload_dir(tmp_path: Path):
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("do not delete")

    assert safe_delete_file(outside_file) is False
    assert outside_file.exists()

    settings = config.get_settings()
    assert safe_delete_file(settings.UPLOAD_DIR) is False
    assert settings.UPLOAD_DIR.exists()


def test_api_pdf_and_text_reject_path_traversal(test_client, tmp_path: Path):
    # Place a secret file outside UPLOAD_DIR
    secret = tmp_path / "outside_secret.txt"
    secret.write_text("SECRET_DATA")

    for bad_doc in ["../../outside_secret.txt", "/etc/passwd", r"..\..\outside_secret.txt", "bad\x00.pdf"]:
        res_pdf = test_client.get("/api/documents/demo-session/pdf", params={"document_name": bad_doc})
        assert res_pdf.status_code == 400, f"Expected 400 for pdf traversal {bad_doc!r}, got {res_pdf.status_code}"

        res_txt = test_client.get("/api/documents/demo-session/text", params={"document_name": bad_doc})
        assert res_txt.status_code == 400, f"Expected 400 for text traversal {bad_doc!r}, got {res_txt.status_code}"

    # Malicious session_id in query/path
    res_bad_sid = test_client.get("/api/documents/..evil/pdf", params={"document_name": "contract.pdf"})
    assert res_bad_sid.status_code == 400


def test_api_upload_rejects_malicious_filename_and_session_id(test_client):
    # Async upload with malicious filename
    res = test_client.post(
        "/api/documents/upload",
        files={"file": ("../../evil.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
        data={"session_id": "valid-session"},
    )
    assert res.status_code == 400

    # Async upload with malicious session_id
    res_sid = test_client.post(
        "/api/documents/upload",
        files={"file": ("valid.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
        data={"session_id": "../../escape"},
    )
    assert res_sid.status_code == 400

    # Sync upload with malicious filename
    res_sync = test_client.post(
        "/api/upload",
        files=[("files", (r"..\..\evil.txt", b"hello world", "text/plain"))],
        data={"session_id": "valid-session"},
    )
    assert res_sync.status_code == 400

    # Sync upload with malicious session_id
    res_sync_sid = test_client.post(
        "/api/upload",
        files=[("files", ("valid.txt", b"hello world", "text/plain"))],
        data={"session_id": "../bad-session"},
    )
    assert res_sync_sid.status_code == 400


def test_api_pdf_serves_valid_uploaded_file(test_client):
    settings = config.get_settings()
    valid_path = resolve_session_upload_path(settings.UPLOAD_DIR, "sess-ok", "clean.pdf")
    valid_path.write_bytes(b"%PDF-1.4\n%%EOF\n")

    res = test_client.get("/api/documents/sess-ok/pdf", params={"document_name": "clean.pdf"})
    assert res.status_code == 200
    assert res.content.startswith(b"%PDF-1.4")


# ----------------------------------------------------------------------
# 2. Honest OCR Behavior Tests
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "size",
    [(1800, 900), (600, 300), (1400, 800), (700, 400), (1400, 1000), (1200, 1600), (1500, 1200)],
)
def test_ocr_never_returns_hardcoded_fixture_text_when_engines_unavailable(size, monkeypatch):
    """Blank images matching old fixture dimensions must return ('', 0.0) when OCR engines are unavailable."""
    backend = PyMuPDFBackend()
    blank = Image.new("RGB", size, color="white")

    # Simulate all OCR backends unavailable
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in ("pytesseract", "rapidocr_onnxruntime"):
            raise ImportError(f"Simulated missing {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(Path, "exists", lambda self: False if "tesseract" in str(self) else os.path.exists(self))

    text, conf = backend._ocr_image(blank)
    assert text == ""
    assert conf == 0.0


def test_ocr_mocked_engine_integrates_with_image_parsing(tmp_path: Path, monkeypatch):
    """Mocking _ocr_image verifies OCR output is cleanly threaded into ParsedDocument."""
    img_path = tmp_path / "scan.png"
    Image.new("RGB", (400, 200), color="white").save(img_path)

    backend = PyMuPDFBackend()
    monkeypatch.setattr(backend, "_ocr_image", lambda _img: ("Recognized Invoice #42", 0.91))

    parsed = backend.parse(img_path, filename="scan.png")
    assert parsed.total_pages == 1
    assert parsed.pages[0].extraction_method == "ocr"
    assert parsed.pages[0].text == "Recognized Invoice #42"
    assert parsed.pages[0].ocr_confidence == 0.91


def test_digital_pdf_extraction_independent_of_ocr():
    """Digital PDFs extract text via text_layer without needing any OCR engine."""
    backend = PyMuPDFBackend()
    parsed = backend.parse_pdf(FIXTURES_DIR / "digital_doc.pdf", filename="digital_doc.pdf")
    assert parsed.total_pages == 1
    assert parsed.pages[0].extraction_method == "text_layer"
    assert "ACME Cloud Services Agreement" in parsed.pages[0].text


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Requires locally installed tesseract binary")
def test_real_tesseract_ocr_on_scanned_fixture():
    backend = PyMuPDFBackend()
    parsed = backend.parse(FIXTURES_DIR / "scanned_invoice.png", filename="scanned_invoice.png")
    assert parsed.pages[0].extraction_method == "ocr"
    assert len(parsed.pages[0].text.strip()) > 0
    assert (parsed.pages[0].ocr_confidence or 0.0) > 0.0


# ----------------------------------------------------------------------
# 3. Contract Comparison Background Task & SSE Streaming Tests
# ----------------------------------------------------------------------


def test_process_comparison_task_completes_without_false_failure():
    emitted_events = []

    def capture_event(doc_id, payload):
        emitted_events.append((doc_id, dict(payload)))

    with (
        patch("services.tasks.publish_status_event", side_effect=capture_event),
        patch("services.comparison.service.ComparisonService.run_comparison") as mock_run,
    ):
        mock_run.return_value = MagicMock(status="ready")
        result = process_comparison_task("comp-123", "doc-a", "doc-b")

    assert result == {"status": "ready", "comparison_id": "comp-123"}
    statuses = [ev["status"] for _, ev in emitted_events]
    assert statuses == ["processing", "ready"]
    assert "failed" not in statuses


def test_comparison_events_sse_endpoint_streams_valid_sse(test_client):
    with database.get_db() as db:
        doc_a = Document(filename="a.pdf", status="ready")
        doc_b = Document(filename="b.pdf", status="ready")
        db.add_all([doc_a, doc_b])
        db.commit()
        db.refresh(doc_a)
        db.refresh(doc_b)

        comp = Comparison(doc_a=doc_a.id, doc_b=doc_b.id, status="ready")
        db.add(comp)
        db.commit()
        db.refresh(comp)
        comp_id = comp.id

    res = test_client.get(f"/api/comparisons/{comp_id}/events")
    assert res.status_code == 200
    assert "text/event-stream" in res.headers.get("content-type", "")

    data_lines = [line for line in res.text.splitlines() if line.startswith("data: ")]
    assert len(data_lines) >= 1
    first_payload = json.loads(data_lines[0][len("data: ") :])
    assert first_payload["comparison_id"] == comp_id
    assert first_payload["status"] == "ready"


def test_comparison_events_sse_streams_live_queued_events(test_client):
    with database.get_db() as db:
        doc_a = Document(filename="a.pdf", status="ready")
        doc_b = Document(filename="b.pdf", status="ready")
        db.add_all([doc_a, doc_b])
        db.commit()
        db.refresh(doc_a)
        db.refresh(doc_b)

        comp = Comparison(doc_a=doc_a.id, doc_b=doc_b.id, status="queued")
        db.add(comp)
        db.commit()
        db.refresh(comp)
        comp_id = comp.id

    def fake_subscribe(_cid):
        yield {"comparison_id": comp_id, "status": "processing", "stage_message": "Aligning"}
        yield {"comparison_id": comp_id, "status": "ready", "stage_message": "Done"}

    with patch("api.comparisons.subscribe_status_events", side_effect=fake_subscribe):
        res = test_client.get(f"/api/comparisons/{comp_id}/events")

    assert res.status_code == 200
    payloads = [json.loads(line[len("data: ") :]) for line in res.text.splitlines() if line.startswith("data: ")]
    statuses = [p["status"] for p in payloads]
    assert "queued" in statuses
    assert "processing" in statuses
    assert "ready" in statuses


# ----------------------------------------------------------------------
# 4. Async OpenAI Streaming Tests
# ----------------------------------------------------------------------


class _MockAsyncStream:
    def __init__(self, tokens):
        self._tokens = list(tokens)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._tokens:
            raise StopAsyncIteration
        tok = self._tokens.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=tok))])

    async def close(self):
        self.closed = True


def test_llm_service_generate_answer_stream_uses_async_openai():
    mock_stream = _MockAsyncStream(["Payment is due ", "in 30 days 【", "1】."])
    mock_async_client = MagicMock()
    mock_async_client.chat.completions.create = AsyncMock(return_value=mock_stream)

    service = LLMService(base_url="https://api.openai.com/v1", api_key="sk-test-key", model="gpt-4o-mini")
    service.async_client = mock_async_client

    async def collect():
        out = []
        async for tok in service.generate_answer_stream(
            "What are payment terms?",
            [{"source_file": "contract.pdf", "page": 1, "text": "Invoices are payable in 30 days."}],
        ):
            out.append(tok)
        return "".join(out)

    answer = asyncio.run(collect())
    assert answer == "Payment is due in 30 days [1]."
    assert mock_async_client.chat.completions.create.await_count == 1
    assert mock_stream.closed is True


# ----------------------------------------------------------------------
# 5. Async Document Upload Filename Metadata Tests
# ----------------------------------------------------------------------


def test_async_document_pipeline_preserves_original_filename(tmp_path: Path):
    """process_document_pipeline must use Document.filename, never the '{session_id}_' disk prefix."""
    sid = "sess-abc123"
    original_name = "master_services_agreement.txt"
    disk_file = tmp_path / f"{sid}_{original_name}"
    disk_file.write_text("Section 1. Payment Terms. Invoices are payable within 30 days.", encoding="utf-8")

    doc = database.create_document(
        filename=original_name,
        mime_type="text/plain",
        session_id=sid,
        status="queued",
    )
    doc_id = doc["id"]

    emitted_filenames = []

    def capture_event(_did, payload):
        if "filename" in payload:
            emitted_filenames.append(payload["filename"])

    fake_embedder = MagicMock()
    fake_embedder.embed.side_effect = lambda texts, **kwargs: [[0.1] * 384 for _ in texts]
    fake_registry = MagicMock()
    fake_registry.embedding_model = fake_embedder

    with (
        patch("services.tasks.publish_status_event", side_effect=capture_event),
        patch("services.ingestion.pipeline.get_model_registry", return_value=fake_registry),
    ):
        result = process_document_pipeline(doc_id, str(disk_file), session_id=sid)

    assert result["status"] == "ready"
    assert all(fn == original_name for fn in emitted_filenames)
    assert all(not fn.startswith(f"{sid}_") for fn in emitted_filenames)

    session_info = database.get_session(sid)
    assert session_info is not None
    assert original_name in session_info["file_names"]
    assert f"{sid}_{original_name}" not in session_info["file_names"]

    from models.orm import Chunk

    with database.get_db() as db:
        chunks = db.query(Chunk).filter(Chunk.document_id == doc_id).all()
        assert len(chunks) >= 1
        for ch in chunks:
            assert ch.filename == original_name
            assert f"{sid}_" not in ch.content


def test_sync_upload_uses_shared_ingestion_pipeline_and_preserves_filename(test_client):
    """POST /api/upload uses shared ingestion helpers and preserves clean filenames."""
    fake_embedder = MagicMock()
    fake_embedder.embed.side_effect = lambda texts, **kwargs: [[0.1] * 384 for _ in texts]
    fake_registry = MagicMock()
    fake_registry.embedding_model = fake_embedder

    with patch("services.ingestion.pipeline.get_model_registry", return_value=fake_registry):
        res = test_client.post(
            "/api/upload",
            files=[("files", ("service_terms.txt", b"Section 1. Payment is due in 30 days.", "text/plain"))],
            data={"session_id": "sync-sess-1"},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["session_id"] == "sync-sess-1"
    assert body["processed_files"] == 1
    assert body["chunk_count"] >= 1
    assert body["document_metadata"][0]["filename"] == "service_terms.txt"


# ----------------------------------------------------------------------
# 6. CORS Fallback Configuration Tests
# ----------------------------------------------------------------------


def test_cors_config_configured_origins_enables_credentials():
    cfg = main.build_cors_config(["http://localhost:3000", "https://app.example.com"])
    assert cfg["allow_origins"] == ["http://localhost:3000", "https://app.example.com"]
    assert cfg["allow_credentials"] is True


def test_cors_config_empty_or_whitespace_uses_safe_wildcard_without_credentials(monkeypatch):
    for raw in [[], ["", "   "]]:
        cfg = main.build_cors_config(raw)
        assert cfg["allow_origins"] == ["*"]
        assert cfg["allow_credentials"] is False

    cfg_star = main.build_cors_config(["*"])
    assert cfg_star["allow_origins"] == ["*"]
    assert cfg_star["allow_credentials"] is False

    monkeypatch.setenv("FRONTEND_ORIGIN", "   ")
    monkeypatch.setenv("CORS_ORIGINS", "  ,  ")
    s = config.reload_settings()
    assert s.CORS_ORIGINS == []
    cfg_env = main.build_cors_config(s.CORS_ORIGINS)
    assert cfg_env["allow_origins"] == ["*"]
    assert cfg_env["allow_credentials"] is False


# ----------------------------------------------------------------------
# 7. Canonical Route Registration & Feature Flag Default Tests
# ----------------------------------------------------------------------


def test_openapi_routes_are_canonical_without_duplicates_or_double_prefix():
    schema = main.app.openapi()
    paths = list(schema["paths"].keys())
    assert "/" in paths
    for p in paths:
        assert not p.startswith("/api/api/"), f"Double prefix found: {p}"
        if p != "/":
            assert p.startswith("/api/"), f"Non-canonical unprefixed route found: {p}"

    # Verify key canonical endpoints exist and legacy unprefixed forms are absent
    for expected in [
        "/api/documents/upload",
        "/api/comparisons",
        "/api/comparisons/{comparison_id}/events",
        "/api/graph",
        "/api/analytics",
        "/api/search",
    ]:
        assert expected in paths
    for legacy in ["/documents/upload", "/comparisons", "/graph", "/analytics", "/search"]:
        assert legacy not in paths


def test_feature_flag_defaults_are_false(monkeypatch):
    monkeypatch.delenv("VISION_ENABLED", raising=False)
    monkeypatch.delenv("NLI_ENABLED", raising=False)
    s = config.reload_settings()
    assert s.VISION_ENABLED is False
    assert s.NLI_ENABLED is False


# ----------------------------------------------------------------------
# 8. Magic-Byte Spoofing, Filename Length, Error Sanitization & Async Tests
# ----------------------------------------------------------------------


def test_spoofed_extension_magic_bytes_rejected(test_client, tmp_path: Path):
    from services.ingestion.router import validate_and_detect_file_type

    spoofed_pdf = tmp_path / "evil.pdf"
    spoofed_pdf.write_text("<html><script>alert(1)</script></html>", encoding="utf-8")
    with pytest.raises(ValueError):
        validate_and_detect_file_type(spoofed_pdf)

    spoofed_png = tmp_path / "shell.png"
    spoofed_png.write_text("#!/bin/sh\necho pwned", encoding="utf-8")
    with pytest.raises(ValueError):
        validate_and_detect_file_type(spoofed_png)

    # Async upload rejects spoofed PDF at the boundary with 400 and leaves no file on disk
    settings = config.get_settings()
    res = test_client.post(
        "/api/documents/upload",
        files={"file": ("spoofed.pdf", b"<html><script>alert(1)</script></html>", "application/pdf")},
        data={"session_id": "spoof-sess"},
    )
    assert res.status_code == 400
    assert not (settings.UPLOAD_DIR / "spoof-sess_spoofed.pdf").exists()


def test_overlong_filename_rejected(tmp_path: Path):
    from core.path_security import sanitize_filename

    with pytest.raises(PathSecurityError):
        sanitize_filename("a" * 252 + ".pdf")


def test_500_errors_do_not_leak_internal_secrets(test_client):
    doc = database.create_document(
        filename="secret.txt", mime_type="text/plain", session_id="leak-sess", status="ready"
    )
    database.save_session("leak-sess", ["secret.txt"])
    database.save_chunks("leak-sess", [{"page": 1, "source_file": "secret.txt", "text": "hello"}], [[0.1] * 384])

    secret_dsn = "postgresql://admin:super_secret_pw@internal-db:5432/prod"
    with patch("services.report_generator.DocumentReportService.generate_report", side_effect=RuntimeError(secret_dsn)):
        rep_res = test_client.post(f"/api/documents/{doc['id']}/report")
    assert rep_res.status_code == 500
    assert "super_secret_pw" not in rep_res.text

    with (
        patch("services.llm_service.LLMService.is_configured", return_value=True),
        patch("services.llm_service.LLMService.generate_answer", side_effect=RuntimeError(secret_dsn)),
        patch(
            "api.query._retrieve_chunks_for_query",
            return_value=([{"page": 1, "text": "hi", "source_file": "secret.txt"}], "hybrid", 0, 1),
        ),
    ):
        q_res = test_client.post("/api/query", json={"session_id": "leak-sess", "question": "What is here?"})
    assert q_res.status_code == 500
    assert "super_secret_pw" not in q_res.text


def test_generate_suggested_questions_async_and_cancellation():
    from api.documents import generate_suggested_questions_async

    mock_resp = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="What is the term?\nWho are the parties?\nWhat is the fee?")
            )
        ]
    )
    mock_async_client = MagicMock()
    mock_async_client.chat.completions.create = AsyncMock(return_value=mock_resp)
    fake_llm = SimpleNamespace(async_client=mock_async_client, client=None, model="gpt-4o-mini")

    with (
        patch("core.config.Settings.is_llm_configured", return_value=True),
        patch("services.llm_service.get_llm_service", return_value=fake_llm),
    ):
        qs = asyncio.run(generate_suggested_questions_async("msa.pdf", [{"text": "Sample text"}]))
    assert len(qs) == 3
    assert mock_async_client.chat.completions.create.await_count == 1

    # Verify asyncio.CancelledError is propagated, not swallowed
    mock_async_client.chat.completions.create = AsyncMock(side_effect=asyncio.CancelledError())
    with (
        patch("core.config.Settings.is_llm_configured", return_value=True),
        patch("services.llm_service.get_llm_service", return_value=fake_llm),
        pytest.raises(asyncio.CancelledError),
    ):
        asyncio.run(generate_suggested_questions_async("msa.pdf", [{"text": "Sample text"}]))


def test_load_cached_summary_report_chunks_reads_json_fields():
    from api.query import _load_cached_summary_report_chunks
    from models.orm import DocumentSummary, DocumentReport

    doc = database.create_document(
        filename="cached.pdf", mime_type="application/pdf", session_id="cache-sess", status="ready"
    )
    with database.get_db() as db:
        db.add(
            DocumentSummary(
                document_id=doc["id"],
                status="ready",
                summary_json={
                    "main_purpose": "Governs SaaS licensing.",
                    "important_points": ["99.9% SLA", "Net 30 payment"],
                    "conclusion": "Standard commercial agreement.",
                },
            )
        )
        db.add(
            DocumentReport(
                document_id=doc["id"],
                report_json={
                    "executive_summary": "Low overall risk.",
                    "risks": [{"text": "Auto-renewal clause"}],
                    "important_findings": [{"text": "Liability capped at fees"}],
                },
            )
        )

    chunks = _load_cached_summary_report_chunks("cache-sess", ["cached.pdf"])
    assert len(chunks) == 2
    assert "Governs SaaS licensing." in chunks[0]["text"]
    assert "Low overall risk." in chunks[1]["text"]
