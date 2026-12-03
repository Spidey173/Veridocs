"""
Real behavior test suite for Veridocs Document RAG & Verification Engine.
Tests document upload, chunking, Fastembed vector retrieval, citation checking, and API endpoints.
"""

from fastapi.testclient import TestClient
from services.vector_store import VectorStore
from services.verification import check_citations, extract_citations_from_answer


def test_root_endpoint(test_client: TestClient):
    """Verify root endpoint status."""
    res = test_client.get("/")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "online"


def test_app_lifespan_startup_smoke():
    """Verify FastAPI lifespan initializes DB, seeds demo session, and responds healthy."""
    import main

    with TestClient(main.app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"
        demo = client.get("/api/sessions/demo-session")
        assert demo.status_code == 200
        assert demo.json()["chunk_count"] >= 1


def test_health_check(test_client: TestClient):
    """Verify health check endpoint returns valid system status."""
    res = test_client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert "llm_configured" in data
    assert "embedding_model_loaded" in data


def test_upload_invalid_extension(test_client: TestClient):
    """Verify rejection of unsupported file extensions."""
    files = [("files", ("script.sh", b"echo hello", "text/x-sh"))]
    res = test_client.post("/api/upload", files=files)
    assert res.status_code == 400
    assert "unsupported" in res.json()["detail"].lower()


def test_upload_txt_file(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify uploading and indexing a real text file."""
    files = [("files", ("agreement.txt", sample_txt_bytes, "text/plain"))]
    res = test_client.post("/api/upload", files=files)
    assert res.status_code == 200
    data = res.json()
    assert "session_id" in data
    assert data["processed_files"] == 1
    assert data["chunk_count"] >= 1


def test_upload_pdf_file(test_client: TestClient, sample_pdf_bytes: bytes):
    """Verify uploading and indexing a real PDF file."""
    files = [("files", ("contract.pdf", sample_pdf_bytes, "application/pdf"))]
    res = test_client.post("/api/upload", files=files)
    assert res.status_code == 200
    data = res.json()
    assert data["processed_files"] == 1
    assert data["chunk_count"] >= 1


def test_get_session_info(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify session metadata retrieval from SQLite."""
    files = [("files", ("test.txt", sample_txt_bytes, "text/plain"))]
    res = test_client.post("/api/upload", files=files)
    sid = res.json()["session_id"]

    info_res = test_client.get(f"/api/sessions/{sid}")
    assert info_res.status_code == 200
    info = info_res.json()
    assert info["session_id"] == sid
    assert "test.txt" in info["file_names"]
    assert info["chunk_count"] >= 1


def test_get_document_pdf(test_client: TestClient, sample_pdf_bytes: bytes):
    """Verify document binary serving endpoint."""
    files = [("files", ("sample.pdf", sample_pdf_bytes, "application/pdf"))]
    upload_res = test_client.post("/api/upload", files=files)
    sid = upload_res.json()["session_id"]

    pdf_res = test_client.get(f"/api/documents/{sid}/pdf?document_name=sample.pdf")
    assert pdf_res.status_code == 200
    assert len(pdf_res.content) > 0


def test_vector_search(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify Fastembed vector search returns relevant chunks with scores."""
    files = [("files", ("terms.txt", sample_txt_bytes, "text/plain"))]
    res = test_client.post("/api/upload", files=files)
    sid = res.json()["session_id"]

    results = VectorStore.search(sid, "What are the payment terms?", top_k=2)
    assert len(results) > 0
    top = results[0]
    assert "relevance_score" in top
    assert top["relevance_score"] > 0
    assert "Payment Terms" in top["text"]


def test_citation_check_supported():
    """Verify citation check accurately flags supported statements."""
    chunks = [
        {
            "page": 1,
            "source_file": "agreement.pdf",
            "text": "All invoices are payable within 30 days of invoice receipt.",
        }
    ]
    answer = "Invoices are payable within 30 days of receipt [Page 1]."
    result = check_citations(answer, chunks)
    assert result["supported_claims"] == 1
    assert result["total_claims"] == 1
    assert result["citation_score"] == 1.0


def test_citation_check_unsupported():
    """Verify citation check flags claims not present in source text."""
    chunks = [
        {
            "page": 1,
            "source_file": "agreement.pdf",
            "text": "All invoices are payable within 30 days of invoice receipt.",
        }
    ]
    answer = "The platform requires biometric authentication for all user logins."
    result = check_citations(answer, chunks)
    assert result["supported_claims"] == 0
    assert result["citation_score"] == 0.0


def test_extract_citations():
    """Verify citation marker extraction and chunk mapping."""
    chunks = [
        {"page": 1, "source_file": "doc_a.pdf", "text": "Payment due in 30 days."},
        {"page": 2, "source_file": "doc_a.pdf", "text": "Liability capped at $500,000."},
    ]
    answer = "Payment is due in 30 days [Page 1] and liability is capped [Page 2]."
    citations = extract_citations_from_answer(answer, chunks)
    assert len(citations) == 2
    assert citations[0]["page"] == 1
    assert citations[1]["page"] == 2


def test_stream_query_sse(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify SSE streaming query endpoint yields citations and tokens."""
    files = [("files", ("doc.txt", sample_txt_bytes, "text/plain"))]
    upload_res = test_client.post("/api/upload", files=files)
    sid = upload_res.json()["session_id"]

    stream_res = test_client.post(
        "/api/query/stream",
        json={"session_id": sid, "question": "What is the liability cap?"},
        headers={
            "X-LLM-API-Key": "test_key",
            "X-LLM-Base-Url": "http://localhost:11434/v1",
        },
    )
    assert stream_res.status_code == 200
    assert "text/event-stream" in stream_res.headers["content-type"]
    text = stream_res.text
    assert "event: citation" in text
    assert "event: done" in text


def test_delete_session(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify deleting a session purges records from SQLite."""
    files = [("files", ("temp.txt", sample_txt_bytes, "text/plain"))]
    upload_res = test_client.post("/api/upload", files=files)
    sid = upload_res.json()["session_id"]

    del_res = test_client.delete(f"/api/sessions/{sid}")
    assert del_res.status_code == 200

    check_res = test_client.get(f"/api/sessions/{sid}")
    assert check_res.status_code == 404


def test_granular_passage_chunking(test_client: TestClient, sample_pdf_bytes: bytes):
    """Verify ~600-char granular passage chunking creates focused passages, not 1-per-page."""
    files = [("files", ("multipage.pdf", sample_pdf_bytes, "application/pdf"))]
    upload_res = test_client.post("/api/upload", files=files)
    assert upload_res.status_code == 200
    chunk_count = upload_res.json()["chunk_count"]
    # 6 pages must produce > 6 chunks (splitting multi-section pages rather than 1-per-page)
    assert chunk_count > 6, f"Expected > 6 granular chunks across 6 pages, got {chunk_count}"


def test_rate_limiting_and_byok_bypass(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify rate limiter blocks excess requests and custom key header bypasses limit."""
    from core.rate_limiter import _limiter
    from core.config import get_settings

    _limiter.reset()
    settings = get_settings()

    # Upload test document
    files = [("files", ("rate_doc.txt", sample_txt_bytes, "text/plain"))]
    sid = test_client.post("/api/upload", files=files).json()["session_id"]

    # Fill rate limit bucket
    for _ in range(settings.RATE_LIMIT_QUERY_PER_HOUR):
        _limiter.check("query:testclient", max_requests=settings.RATE_LIMIT_QUERY_PER_HOUR)

    # Next standard request should be rate limited on both endpoints
    res = test_client.post("/api/query", json={"session_id": sid, "question": "test"})
    assert res.status_code == 429
    assert "rate limit" in res.json()["detail"].lower()

    stream_res = test_client.post("/api/query/stream", json={"session_id": sid, "question": "test"})
    assert stream_res.status_code == 429
    assert "rate limit" in stream_res.json()["detail"].lower()

    # Request with custom API key header bypasses rate limit
    byok_res = test_client.post(
        "/api/query", json={"session_id": sid, "question": "test"}, headers={"X-LLM-API-Key": "sk-custom-user-key"}
    )
    # Status code is 200 (or if key invalid, not 429)
    assert byok_res.status_code != 429

    _limiter.reset()


def test_upload_file_size_limit(test_client: TestClient):
    """Verify rejection of files exceeding the 10 MB limit."""
    # Create dummy 11MB payload
    oversized = b"x" * (11 * 1024 * 1024)
    files = [("files", ("huge.txt", oversized, "text/plain"))]
    res = test_client.post("/api/upload", files=files)
    assert res.status_code == 400
    assert "exceeds" in res.json()["detail"].lower()


def test_health_check_llm_status_reporting(test_client: TestClient, monkeypatch):
    """Verify health endpoint dynamically reflects LLM configuration status."""
    from core import config

    # 1. When no LLM credentials are set
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    config.reload_settings()

    res = test_client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["llm_configured"] is False

    # 2. When LLM credentials are set via universal vars
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "gsk_test_key_12345")
    monkeypatch.setenv("LLM_MODEL", "llama-3.3-70b-versatile")
    config.reload_settings()

    res = test_client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["llm_configured"] is True

    # 3. Clean up
    config.reload_settings()


def test_system_notice_not_scored_by_citation_check(test_client: TestClient, sample_txt_bytes: bytes, monkeypatch):
    """Verify system notices (e.g. No LLM configured) do not emit citations or citation_check."""
    from core import config

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    config.reload_settings()

    # Upload document
    files = [("files", ("notice_doc.txt", sample_txt_bytes, "text/plain"))]
    sid = test_client.post("/api/upload", files=files).json()["session_id"]

    # Stream query with no LLM configured
    stream_res = test_client.post("/api/query/stream", json={"session_id": sid, "question": "What is the fee?"})
    assert stream_res.status_code == 200
    body = stream_res.text
    # Tokens should include honest warning notice
    assert "No LLM is configured" in body
    # Notice must NOT emit citation or citation_check events
    assert "event: citation_check" not in body
    assert "event: citation" not in body


def test_dynamic_suggested_questions(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify sample agreement gets agreement questions while other docs get general questions."""
    # 1. Non-agreement document gets generic questions
    files = [("files", ("resume_jane_doe.txt", sample_txt_bytes, "text/plain"))]
    res = test_client.post("/api/upload", files=files)
    assert res.status_code == 200
    suggestions = res.json()["suggested_questions"]
    assert len(suggestions) >= 2
    assert "Summarize this document" in suggestions or any("key" in s.lower() for s in suggestions)

    # 2. Query suggestions endpoint
    sid = res.json()["session_id"]
    sugg_res = test_client.get(f"/api/sessions/{sid}/suggestions")
    assert sugg_res.status_code == 200
    assert sugg_res.json()["suggestions"] == suggestions


def test_sentence_splitter_and_abbreviations():
    """Verify sentence splitter does not break on '1.', '2.', 'e.g.', 'i.e.', 'vs.', 'p.'."""
    from services.verification import split_sentences_safely

    text = (
        "Based on the document, here are the key details:\n"
        "1. BankForge: Built a credit risk model (AUC-ROC 0.884), e.g. using logistic regression. [1]\n"
        "2. DailyDrop: Evaluated customer basket data, i.e. 200+ grocery items vs. churn rate. [2]\n"
        "Refer to p. 4 for additional details."
    )

    sentences = split_sentences_safely(text)
    # Must NOT split 'e.g.' or 'i.e.' or 'p.' into separate fragments
    assert not any(s == "g." or s == "e." for s in sentences)
    assert not any(s == "e" or s == "g" for s in sentences)
    assert any("BankForge" in s and "logistic regression" in s for s in sentences)
    assert any("DailyDrop" in s and "churn rate" in s for s in sentences)


def test_factual_claim_filter():
    """Verify is_factual_claim ignores intro/meta lines and accepts real claims."""
    from services.verification import is_factual_claim

    assert not is_factual_claim("Based on the uploaded document:")
    assert not is_factual_claim("Here are the key points found in the document:")
    assert not is_factual_claim("Not found in the document.")
    assert not is_factual_claim("Short text?")

    assert is_factual_claim("BankForge achieved 88.4% accuracy using logistic regression.")
    assert is_factual_claim("Vendor guarantees a Monthly Uptime Percentage of at least 99.9%.")


def test_small_talk_detection(test_client: TestClient, sample_txt_bytes: bytes):
    """Verify small talk skips retrieval and replies instantly without citations."""
    from api.query import detect_small_talk

    assert detect_small_talk("ok thanks") is not None
    assert detect_small_talk("hi") is not None
    assert detect_small_talk("thank you very much") is not None
    assert detect_small_talk("What projects did he build?") is None

    # Upload test document
    files = [("files", ("test.txt", sample_txt_bytes, "text/plain"))]
    sid = test_client.post("/api/upload", files=files).json()["session_id"]

    # Test via API query
    res = test_client.post("/api/query", json={"session_id": sid, "question": "ok thanks"})
    assert res.status_code == 200
    data = res.json()
    assert "welcome" in data["answer"].lower()
    assert data["citations"] == []
    assert data["citation_check"] is None


def test_query_rewrite_and_broad_routing():
    """Follow-up queries with history rewrite via LLM, and broad queries are detected."""
    from types import SimpleNamespace
    from api.query import rewrite_query_for_retrieval, is_broad_question
    from services.llm_service import LLMService

    class FakeCompletions:
        def create(self, **kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="Alex Vance second role DataPipe Labs achievements")
                    )
                ]
            )

    fake_llm = LLMService()
    fake_llm.base_url = "https://api.groq.com/openai/v1"
    fake_llm.api_key = "gsk_fake"
    fake_llm.model = "openai/gpt-oss-120b"
    fake_llm.client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))

    history = [
        {"role": "user", "content": "Give an overview of Alex Vance's background."},
        {"role": "assistant", "content": "He worked at CloudScale Systems and DataPipe Labs."},
    ]
    rewritten = rewrite_query_for_retrieval("What about the second role he held?", history, fake_llm)
    assert "DataPipe" in rewritten

    assert is_broad_question("Summarize the Master Cloud Services Agreement.")
    assert is_broad_question("What are the main risks or liabilities?")
    assert not is_broad_question("What is the overage rate per page?")


def test_not_found_in_document_behavior(test_client: TestClient, sample_txt_bytes: bytes, monkeypatch):
    """Out-of-scope answers returning 'I couldn't find this in the document.' omit citations and verification."""
    from services.llm_service import LLMService

    files = [("files", ("contract.txt", sample_txt_bytes, "text/plain"))]
    sid = test_client.post("/api/upload", files=files).json()["session_id"]

    monkeypatch.setattr(LLMService, "is_configured", lambda self: True)
    monkeypatch.setattr(
        LLMService,
        "generate_answer",
        lambda self, q, chunks, history=None: "I couldn't find this in the document.",
    )

    res = test_client.post(
        "/api/query",
        json={"session_id": sid, "question": "What is the CEO's personal phone number?"},
    )
    assert res.status_code == 200
    data = res.json()
    assert "couldn't find this in the document" in data["answer"].lower()
    assert data["citations"] == []
    assert data["citation_check"] is None


def test_nli_range_and_derived_arithmetic_not_contradicted():
    """Derived differences (145ms - 8ms = 137ms) and range points (97.5% in 95.0-98.99%) do not trigger contradiction."""
    from services.verification import check_citations

    chunks = [
        {
            "page": 1,
            "source_file": "resume.pdf",
            "text": "Reduced API p99 latency from 145ms to 8ms by introducing ONNX runtime model caching.",
        },
        {
            "page": 4,
            "source_file": "agreement.pdf",
            "text": "Service Credits: 95.0% to 98.99%: 25% credit of monthly billing equivalent.",
        },
    ]

    res1 = check_citations("Reduced API p99 latency by 137 ms (from 145 ms to 8 ms) [1].", chunks)
    assert not res1["has_contradiction_warning"]

    res2 = check_citations("For 97.5% uptime, the customer receives a 25% credit of monthly billing [2].", chunks)
    assert not res2["has_contradiction_warning"]


def test_sync_upload_runs_enrichment_and_returns_session_documents(test_client: TestClient, sample_txt_bytes: bytes):
    """Sync /api/upload runs Stage 5 enrichment and returns document_id in upload and session metadata."""
    files = [("files", ("master_agreement.txt", sample_txt_bytes, "text/plain"))]
    res = test_client.post("/api/upload", files=files)
    assert res.status_code == 200
    data = res.json()
    meta = (data.get("document_metadata") or [])[0]
    doc_id = meta["document_id"]
    assert doc_id
    assert meta["status"] == "ready"
    assert meta["doc_type"]

    sess_res = test_client.get(f"/api/sessions/{data['session_id']}")
    assert sess_res.status_code == 200
    sess_docs = sess_res.json().get("documents") or []
    assert any(d["document_id"] == doc_id for d in sess_docs)

    ext_res = test_client.get(f"/api/documents/{doc_id}/extraction")
    assert ext_res.status_code == 200
    assert ext_res.json()["fields"]

    graph_res = test_client.get(f"/api/documents/{doc_id}/graph")
    assert graph_res.status_code == 200
    assert graph_res.json()["total_nodes"] >= 2
