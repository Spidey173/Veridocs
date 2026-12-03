# Veridocs API Reference

Generated directly from the FastAPI OpenAPI schema (`title=Veridocs API`, `version=0.2.0`).

All application routes use the canonical `/api/...` prefix (plus root `GET /`).

## Endpoints Overview

| Method | Path | Summary |
| :--- | :--- | :--- |
| `GET` | `/` | Root |
| `GET` | `/api/analytics` | Get Analytics |
| `POST` | `/api/comparisons` | Create Comparison |
| `GET` | `/api/comparisons/{comparison_id}` | Get Comparison Status |
| `GET` | `/api/comparisons/{comparison_id}/events` | Get Comparison Events |
| `GET` | `/api/comparisons/{comparison_id}/export` | Export Comparison |
| `POST` | `/api/documents/upload` | Upload Document Async |
| `GET` | `/api/documents/{document_id}/entities` | Get Document Entities |
| `GET` | `/api/documents/{document_id}/events` | Stream Document Events |
| `GET` | `/api/documents/{document_id}/extraction` | Get Document Extraction |
| `PUT` | `/api/documents/{document_id}/extraction` | Update Document Extraction |
| `GET` | `/api/documents/{document_id}/flags` | Get Document Flags Endpoint |
| `GET` | `/api/documents/{document_id}/graph` | Get Document Graph Endpoint |
| `GET` | `/api/documents/{document_id}/report` | Get Document Report |
| `POST` | `/api/documents/{document_id}/report` | Generate Document Report |
| `GET` | `/api/documents/{document_id}/report/export` | Export Document Report |
| `POST` | `/api/documents/{document_id}/retry` | Retry Document Processing |
| `GET` | `/api/documents/{document_id}/status` | Get Document Status |
| `GET` | `/api/documents/{document_id}/summary` | Get Document Summary |
| `POST` | `/api/documents/{document_id}/summary` | Create Document Summary |
| `GET` | `/api/documents/{document_id}/tables` | Get Document Extracted Tables |
| `PATCH` | `/api/documents/{document_id}/type` | Override Document Type |
| `GET` | `/api/documents/{document_id}/vision` | Get Document Vision |
| `GET` | `/api/documents/{session_id}/pdf` | Get Document Pdf |
| `GET` | `/api/documents/{session_id}/text` | Get Document Text Pages |
| `GET` | `/api/graph` | Search Cross Document Graph Endpoint |
| `GET` | `/api/health` | Health Check |
| `GET` | `/api/llm/status` | Llm Status |
| `POST` | `/api/query` | Query Documents |
| `POST` | `/api/query/stream` | Stream Query Endpoint |
| `POST` | `/api/search` | Cross Document Search |
| `DELETE` | `/api/sessions/{session_id}` | Delete Session Endpoint |
| `GET` | `/api/sessions/{session_id}` | Get Session Info |
| `DELETE` | `/api/sessions/{session_id}/documents/{document_name}` | Delete Document Endpoint |
| `GET` | `/api/sessions/{session_id}/suggestions` | Get Session Suggestions Endpoint |
| `POST` | `/api/upload` | Upload Documents |

## Endpoint Details

### `GET /`

Root

**Responses:** `200`

### `GET /api/analytics`

Return workspace-wide document, QA verification, and anomaly flag metrics by day.

**Responses:** `200`

### `POST /api/comparisons`

`POST /api/comparisons`: Creates a new comparison job between `doc_a` and `doc_b`,
enqueues the background analysis task, and returns immediately with the job id.

**Responses:** `200`, `422`

### `GET /api/comparisons/{comparison_id}`

`GET /api/comparisons/{comparison_id}`: Returns current status and full diff analysis payload.

**Parameters:**
- `comparison_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/comparisons/{comparison_id}/events`

`GET /api/comparisons/{comparison_id}/events`: Server-Sent Events (SSE) live stream
of comparison pipeline stage transitions.

**Parameters:**
- `comparison_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/comparisons/{comparison_id}/export`

`GET /api/comparisons/{comparison_id}/export`: Exports comparison redline and risk report to Markdown.

**Parameters:**
- `comparison_id` (path, required)

**Responses:** `200`, `422`

### `POST /api/documents/upload`

POST /api/documents/upload: Stores file, creates Document record with status='queued',
enqueues background task, and returns immediately with document_id and status.

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/entities`

Retrieve normalized entities extracted from a document, optionally filtered by label.

**Parameters:**
- `document_id` (path, required)
- `label` (query, optional)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/events`

SSE stream of live progress events for document ingestion:
queued -> parsing -> ocr -> chunking -> embedding -> ready | failed.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/extraction`

Retrieve structured schema extraction and field evidence for a document.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `PUT /api/documents/{document_id}/extraction`

Save user manual edits on extracted fields without overwriting model output.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/flags`

Retrieve rule-based anomaly flags for human reviewer auditing.
Includes plain-language disclaimer ('signals for human review, not accusations'),
severity breakdown, and evidence quotes with page numbers.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/graph`

Retrieve knowledge graph representation of a document:
Nodes: Party, Organization, Person, Date, MoneyAmount, Clause, Document.
Edges: PARTY_TO, PAYS, OWES, SIGNED_BY, EFFECTIVE_ON, REFERENCES, AMENDS, MENTIONED_IN.

**Parameters:**
- `document_id` (path, required)
- `max_nodes` (query, optional)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/report`

`GET /api/documents/{document_id}/report`: Fetch cached report if previously generated.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `POST /api/documents/{document_id}/report`

`POST /api/documents/{document_id}/report`: Generates a comprehensive cited report from summary,
entities/extraction, anomaly flags, and targeted risk retrieval.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/report/export`

`GET /api/documents/{document_id}/report/export?format=md|pdf|docx`:
Export the generated report as Markdown, PDF, or DOCX.

**Parameters:**
- `document_id` (path, required)
- `format` (query, optional)

**Responses:** `200`, `422`

### `POST /api/documents/{document_id}/retry`

Retry processing for a failed document.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/status`

Retrieve current processing status and metadata for a document.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/summary`

`GET /api/documents/{document_id}/summary`: Fetch cached summary status and result.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `POST /api/documents/{document_id}/summary`

`POST /api/documents/{document_id}/summary`: Enqueues map-reduce structured summarization job
(or returns cached ready summary unless `force=True`).

**Parameters:**
- `document_id` (path, required)
- `force` (query, optional)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/tables`

Return all extracted tables for a document (Markdown and structured JSON).

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `PATCH /api/documents/{document_id}/type`

Allow user to manually override classified document type and re-run extraction + graph.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{document_id}/vision`

Retrieve multimodal vision analyses for flagged pages of a document.

**Parameters:**
- `document_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/documents/{session_id}/pdf`

Serve the raw or converted PDF file for in-browser PDF.js rendering.

**Parameters:**
- `session_id` (path, required)
- `document_name` (query, required)

**Responses:** `200`, `422`

### `GET /api/documents/{session_id}/text`

Serve extracted page text for fallback text viewer when PDF rendering is unavailable.

**Parameters:**
- `session_id` (path, required)
- `document_name` (query, required)

**Responses:** `200`, `422`

### `GET /api/graph`

Cross-document graph discovery: trace relationships, contracts, and obligations
associated with an entity across all processed documents.

**Parameters:**
- `entity` (query, optional)
- `max_nodes` (query, optional)

**Responses:** `200`, `422`

### `GET /api/health`

Health check returning real status of embedding model, SQLite DB, and LLM configuration.

**Responses:** `200`

### `GET /api/llm/status`

Return LLM endpoint and model status.

**Responses:** `200`

### `POST /api/query`

Answer a question based on uploaded documents using vector search and LLM.

**Responses:** `200`, `422`

### `POST /api/query/stream`

Stream answer tokens via Server-Sent Events with citations and citation check.

**Responses:** `200`, `422`

### `POST /api/search`

Cross-document hybrid search across the entire document library (when scope='library'
or session_id is omitted) or scoped to a single session. Returns ranked chunks
grouped by document with section_path and page number.

**Responses:** `200`, `422`

### `DELETE /api/sessions/{session_id}`

Delete an active session and purge its files and DB records.

**Parameters:**
- `session_id` (path, required)

**Responses:** `200`, `422`

### `GET /api/sessions/{session_id}`

Retrieve session details and document list.

**Parameters:**
- `session_id` (path, required)

**Responses:** `200`, `422`

### `DELETE /api/sessions/{session_id}/documents/{document_name}`

Delete a single document from session.

**Parameters:**
- `session_id` (path, required)
- `document_name` (path, required)

**Responses:** `200`, `422`

### `GET /api/sessions/{session_id}/suggestions`

Retrieve suggested questions for the active session.

**Parameters:**
- `session_id` (path, required)

**Responses:** `200`, `422`

### `POST /api/upload`

Synchronous batch upload for immediate document indexing.

**Responses:** `200`, `422`
