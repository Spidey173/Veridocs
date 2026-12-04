import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";

import MessageBubble from "@/components/chat/MessageBubble";
import ChatPanel from "@/components/chat/ChatPanel";
import DropZone from "@/components/upload/DropZone";
import FileManager from "@/components/workspace/FileManager";
import WorkspaceLayout from "@/components/workspace/WorkspaceLayout";
import { AnalyticsDashboardBody } from "@/components/workspace/AnalyticsDashboard";
import { useAppStore, type ChatMessage } from "@/lib/store";
import type { CitationInfo, CitationCheckResult, AnalyticsResult } from "@/lib/api";
import { EMPTY_ANALYTICS } from "./fixtures/analytics";

const POPULATED_ANALYTICS: AnalyticsResult = {
  documents_uploaded: 12,
  documents_analyzed: 10,
  questions_asked: 42,
  flags_found: 3,
  avg_verification_score: 0.94,
  by_day: [
    {
      date: "2026-04-01",
      documents_uploaded: 5,
      documents_analyzed: 4,
      questions_asked: 18,
      flags_found: 1,
      avg_verification_score: 0.94,
    },
  ],
};

vi.mock("@/components/pdf-viewer/PDFViewer", () => ({
  default: function MockPdfCanvasViewer() {
    return <div data-testid="pdf-viewer-canvas">PDF Canvas</div>;
  },
}));

function buildSseStream(events: Array<{ event: string; data: Record<string, unknown> }>) {
  const encoder = new TextEncoder();
  const payload = events
    .map((e) => `event: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`)
    .join("");
  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(payload));
      controller.close();
    },
  });
}

describe("Frontend User Interactions", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("1. Citation pill and VerificationDrawer clicks update active page and document", async () => {
    const user = userEvent.setup();
    const citations: CitationInfo[] = [
      {
        citation_id: 1,
        source_file: "msa.pdf",
        page: 7,
        section_path: "Liability",
        highlighted_text: "Total liability shall not exceed $500,000.",
      },
      {
        citation_id: 2,
        source_file: "sow.pdf",
        page: 3,
        section_path: "Payment",
        highlighted_text: "Invoices are net 30 days.",
      },
    ];
    const citationCheck: CitationCheckResult = {
      citation_score: 1.0,
      supported_claims: 1,
      total_claims: 1,
      has_low_confidence_ocr_warning: false,
      has_contradiction_warning: false,
      has_vision_only_warning: false,
      claims: [
        {
          claim: "Liability is capped at $500,000.",
          overlap_score: 0.94,
          is_supported: true,
          status: "supported",
          score: 0.94,
          source_file: "msa.pdf",
          matched_page: 7,
        },
      ],
    };

    const message: ChatMessage = {
      id: "msg-cit-1",
      role: "assistant",
      content: "Liability is capped at $500,000 [1], and invoices are net 30 [2].",
      citations,
      citation_check: citationCheck,
      timestamp: "10:00 AM",
    };

    const highlightCitation = useAppStore.getState().highlightCitation;
    render(
      <MessageBubble
        message={message}
        isLastAssistant={true}
        prevUserMsg="What are the key terms?"
        isQuerying={false}
        copiedId={null}
        onCopy={vi.fn()}
        onHighlightCitation={highlightCitation}
        onOpenKeyModal={vi.fn()}
        onRunQuestion={vi.fn()}
        onRegenerate={vi.fn()}
      />
    );

    await user.click(screen.getByTitle(/Jump to msa\.pdf .* p\.7/i));
    expect(useAppStore.getState().currentPage).toBe(7);
    expect(useAppStore.getState().activeDocumentName).toBe("msa.pdf");
    expect(useAppStore.getState().highlightedCitation?.citation_id).toBe(1);

    await user.click(screen.getByRole("button", { name: /\[2\] sow\.pdf/i }));
    expect(useAppStore.getState().currentPage).toBe(3);
    expect(useAppStore.getState().activeDocumentName).toBe("sow.pdf");
    expect(useAppStore.getState().highlightedCitation?.citation_id).toBe(2);

    // Expand VerificationDrawer and click a cited claim link back to msa.pdf p.7
    await user.click(screen.getByRole("button", { name: /Verified\s*100\s*%\s*grounded/i }));
    expect(screen.getByText(/Page Citations/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^msa\.pdf · Liability · p\.7/i }));
    expect(useAppStore.getState().currentPage).toBe(7);
    expect(useAppStore.getState().activeDocumentName).toBe("msa.pdf");
  });

  it("2. BYOK modal validates keys, toggles visibility, saves to localStorage, and clears key", async () => {
    const user = userEvent.setup();
    useAppStore.setState({ sessionId: "sess-byok" });

    render(<ChatPanel />);

    expect(screen.getByText(/Public demo \(20 queries\/hr per IP\)/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Add Key \(Bypass limits\)/i }));

    expect(screen.getByRole("dialog", { name: /Bring Your Own API Key/i })).toBeInTheDocument();
    const input = screen.getByLabelText("API Key") as HTMLInputElement;
    expect(input.type).toBe("password");

    // Empty save triggers validation alert
    await user.click(screen.getByRole("button", { name: /^Save$/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/Please enter an API key/i);

    // Spaces trigger validation alert
    await user.type(input, "sk test key");
    await user.click(screen.getByRole("button", { name: /^Save$/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/must not contain spaces/i);

    // Visibility toggle flips input type
    await user.click(screen.getByRole("button", { name: /Show API key/i }));
    expect(input.type).toBe("text");
    await user.click(screen.getByRole("button", { name: /Hide API key/i }));
    expect(input.type).toBe("password");

    // Too-short key triggers length validation
    await user.clear(input);
    await user.type(input, "sk_123");
    await user.click(screen.getByRole("button", { name: /^Save$/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/minimum 8 characters/i);

    // Valid key saves and switches status badge
    await user.clear(input);
    await user.type(input, "gsk_valid_secret_key_99");
    await user.click(screen.getByRole("button", { name: /^Save$/i }));

    expect(window.localStorage.getItem("veridocs_user_api_key")).toBe("gsk_valid_secret_key_99");
    expect(screen.getByText(/Custom API key active \(unlimited\)/i)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // Reopen and Clear Key
    await user.click(screen.getByRole("button", { name: /Edit Key/i }));
    await user.click(screen.getByRole("button", { name: /Clear Key/i }));
    expect(window.localStorage.getItem("veridocs_user_api_key")).toBeNull();
    expect(screen.getByText(/Public demo \(20 queries\/hr per IP\)/i)).toBeInTheDocument();
  });

  it("3. DropZone loads sample agreement and handles single & multi-file upload staging", async () => {
    const user = userEvent.setup();

    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: async () => ({
        session_id: "demo-session",
        file_names: ["sample_nda.pdf"],
        documents: [
          {
            id: "doc-demo-1",
            document_id: "doc-demo-1",
            filename: "sample_nda.pdf",
            status: "ready",
            page_count: 5,
            doc_type: "nda",
          },
        ],
        suggested_questions: ["Who are the parties?"],
      }),
    } as Response);

    render(<DropZone />);
    await user.click(screen.getByRole("button", { name: /explore with sample agreement/i }));

    await waitFor(() => {
      expect(useAppStore.getState().sessionId).toBe("demo-session");
      expect(useAppStore.getState().files[0]?.name).toBe("sample_nda.pdf");
    });

    // Now test multi-file staging + removal + Upload & Index via mocked XHR
    useAppStore.setState({ sessionId: null, files: [] });
    class MockXHR {
      status = 200;
      responseText = JSON.stringify({
        session_id: "sess-multi",
        num_documents: 1,
        num_pages: 4,
        num_chunks: 12,
        file_names: ["b.pdf"],
        document_metadata: [
          { document_id: "d-b", filename: "b.pdf", num_pages: 4, status: "ready", doc_type: "contract" },
        ],
        suggested_questions: ["Summarize obligations"],
      });
      upload = { onprogress: null as ((ev: ProgressEvent) => void) | null };
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      open = vi.fn();
      setRequestHeader = vi.fn();
      send = vi.fn(() => {
        if (this.upload.onprogress) {
          this.upload.onprogress({ lengthComputable: true, loaded: 100, total: 100 } as ProgressEvent);
        }
        this.onload?.();
      });
    }
    vi.stubGlobal("XMLHttpRequest", MockXHR);

    const fileA = new File(["%PDF-1.4 a"], "a.pdf", { type: "application/pdf" });
    const fileB = new File(["%PDF-1.4 b"], "b.pdf", { type: "application/pdf" });
    const input = screen.getByLabelText("Upload documents") as HTMLInputElement;
    await user.upload(input, [fileA, fileB]);

    expect(screen.getByText("2 file(s) staged")).toBeInTheDocument();
    // Remove first staged file
    const removeButtons = screen.getAllByRole("button").filter((btn) =>
      btn.parentElement?.textContent?.includes("a.pdf")
    );
    await user.click(removeButtons[0]);
    expect(screen.getByText("1 file(s) staged")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Upload & Index/i }));
    await waitFor(() => {
      expect(useAppStore.getState().sessionId).toBe("sess-multi");
      expect(useAppStore.getState().files).toHaveLength(1);
      expect(useAppStore.getState().files[0].name).toBe("b.pdf");
    });

    // Simulate failed DropZone upload showing error banner
    useAppStore.setState({ sessionId: null, files: [] });
    class FailingXHR extends MockXHR {
      status = 500;
      responseText = JSON.stringify({ detail: "Ingestion storage full" });
    }
    vi.stubGlobal("XMLHttpRequest", FailingXHR);
    const failFile = new File(["%PDF-1.4 bad"], "fail.pdf", { type: "application/pdf" });
    await user.upload(screen.getByLabelText("Upload documents"), failFile);
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Ingestion storage full/i);
    });

    vi.unstubAllGlobals();
  });

  it("4. DropZone rejects files larger than 15MB and unsupported extensions with visible alerts", async () => {
    render(<DropZone />);

    const hugeFile = new File(["x"], "huge.pdf", { type: "application/pdf" });
    Object.defineProperty(hugeFile, "size", { value: 16 * 1024 * 1024 });

    const input = screen.getByLabelText("Upload documents");
    await act(async () => {
      fireEvent.change(input, { target: { files: [hugeFile] } });
    });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/exceeds the 15MB maximum file size limit/i);
    });

    const badFile = new File(["MZ"], "malware.exe", { type: "application/x-msdownload" });
    await act(async () => {
      fireEvent.change(input, { target: { files: [badFile] } });
    });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/unsupported file format/i);
    });
  });

  it("5. FileManager handles failed document retry and updates status via SSE", async () => {
    const user = userEvent.setup();
    const eventSources: MockEventSource[] = [];

    class MockEventSource {
      listeners: Record<string, Array<(ev: MessageEvent) => void>> = {};
      onerror: ((ev: Event) => void) | null = null;
      close = vi.fn();
      constructor(public url: string) {
        eventSources.push(this);
      }
      addEventListener(type: string, cb: (ev: MessageEvent) => void) {
        if (!this.listeners[type]) this.listeners[type] = [];
        this.listeners[type].push(cb);
      }
      emit(type: string, payload: unknown) {
        const ev = { data: JSON.stringify(payload) } as MessageEvent;
        (this.listeners[type] || []).forEach((cb) => cb(ev));
      }
    }
    vi.stubGlobal("EventSource", MockEventSource);

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const target = String(url);
      if (target.includes("/retry")) {
        return {
          ok: true,
          json: async () => ({ document_id: "doc-fail-1", status: "queued" }),
        } as Response;
      }
      if (target.includes("/tables")) {
        return { ok: true, json: async () => ({ tables: [] }) } as Response;
      }
      if (target.includes("/extraction")) {
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }
      return { ok: true, json: async () => ({}) } as Response;
    });

    useAppStore.setState({
      sessionId: "sess-retry",
      activeDocumentName: "broken.pdf",
      files: [
        {
          name: "broken.pdf",
          size: 2048,
          type: "application/pdf",
          documentId: "doc-fail-1",
          status: "failed",
          error: "OCR worker timeout",
        },
      ],
    });

    render(<FileManager />);
    expect(screen.getByText("Failed")).toBeInTheDocument();

    await user.click(screen.getByTitle("Retry processing"));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/documents/doc-fail-1/retry"),
        expect.objectContaining({ method: "POST" })
      );
      expect(useAppStore.getState().files[0].status).toBe("queued");
    });

    expect(eventSources.length).toBeGreaterThan(0);
    await act(async () => {
      eventSources[eventSources.length - 1]?.emit("done", {
        document_id: "doc-fail-1",
        status: "ready",
        page_count: 8,
      });
    });

    await waitFor(() => {
      expect(screen.getByText("Ready")).toBeInTheDocument();
      expect(useAppStore.getState().files[0].pages).toBe(8);
    });

    vi.unstubAllGlobals();
  });

  it("6. AnalyticsDashboardBody transitions cleanly across loading, error + retry, and success states", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();

    const { rerender } = render(
      <AnalyticsDashboardBody data={null} loading={true} error={null} onRetry={onRetry} />
    );
    expect(screen.getByLabelText("Loading analytics skeleton")).toBeInTheDocument();

    rerender(
      <AnalyticsDashboardBody
        data={null}
        loading={false}
        error="HTTP 503: Database unreachable"
        onRetry={onRetry}
      />
    );
    expect(screen.getByText("HTTP 503: Database unreachable")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Retry/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(
      <AnalyticsDashboardBody data={EMPTY_ANALYTICS} loading={false} error={null} onRetry={onRetry} />
    );
    expect(screen.getByText(/No activity yet\./i)).toBeInTheDocument();

    rerender(
      <AnalyticsDashboardBody
        data={POPULATED_ANALYTICS}
        loading={false}
        error={null}
        onRetry={onRetry}
      />
    );
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("94%")).toBeInTheDocument();
    expect(screen.getByText("2026-04-01")).toBeInTheDocument();
  });

  it("7. ChatPanel submits questions, streams SSE response + citations + followups, and handles errors", async () => {
    const user = userEvent.setup();
    useAppStore.setState({
      sessionId: "sess-chat",
      suggestedQuestions: ["Summarize the key dates"],
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
      return {
        ok: true,
        body: buildSseStream([
          { event: "token", data: { text: "The contract expires in 2027 [1]." } },
          {
            event: "citation",
            data: {
              citation_id: 1,
              chunk_id: "c-1",
              source_file: "agreement.pdf",
              page: 4,
              section_path: "Term",
              text_snippet: "Term ends December 31, 2027.",
            },
          },
          {
            event: "citation_check",
            data: {
              citation_score: 1.0,
              supported_claims: 1,
              total_claims: 1,
              unverified_claims: [],
              claim_details: [],
            },
          },
          { event: "followups", data: { suggestions: ["Is renewal automatic?"] } },
          { event: "done", data: {} },
        ]),
      } as unknown as Response;
    });

    render(<ChatPanel />);

    const textarea = screen.getByPlaceholderText(/Ask a question about the document/i);
    await user.type(textarea, "When does it expire?{enter}");

    await waitFor(() => {
      expect(screen.getByText(/The contract expires in 2027/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /\[1\] agreement\.pdf/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Is renewal automatic\?/i })).toBeInTheDocument();
    });

    // Clicking followup submits follow-up query; simulate backend rate limit error
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce({
      ok: false,
      status: 429,
      json: async () => ({ detail: "Rate limit reached (20 requests per hour)." }),
    } as Response);

    await user.click(screen.getByRole("button", { name: /Is renewal automatic\?/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/Rate Limit Reached/i).length).toBeGreaterThan(0);
      expect(screen.getByText(/Rate limit reached \(20 requests per hour\)\./i)).toBeInTheDocument();
    });
  });

  it("8. WorkspaceLayout mobile tabs switch visible columns cleanly", async () => {
    const user = userEvent.setup();
    useAppStore.setState({
      sessionId: "sess-layout",
      files: [{ name: "contract.pdf", size: 1024, type: "application/pdf", status: "ready" }],
      activeDocumentName: "contract.pdf",
    });

    render(<WorkspaceLayout />);

    const docsTab = screen.getByRole("button", { name: /^Documents$/i });
    const pdfTab = screen.getByRole("button", { name: /^PDF Viewer$/i });
    const answersTab = screen.getByRole("button", { name: /^Answers$/i });

    expect(pdfTab.className).toContain("font-semibold");

    await user.click(docsTab);
    expect(docsTab.className).toContain("font-semibold");
    expect(pdfTab.className).not.toContain("font-semibold");

    await user.click(answersTab);
    expect(answersTab.className).toContain("font-semibold");
    expect(docsTab.className).not.toContain("font-semibold");
  });

  it("9. ChatPanel scopes queries to the selected document by default and allows toggling all documents", async () => {
    const user = userEvent.setup();
    const requestBodies: Array<Record<string, unknown>> = [];

    useAppStore.setState({
      sessionId: "sess-scope",
      files: [
        { name: "screenshot.png", size: 1024, type: "image/png", status: "ready" },
        { name: "resume.pdf", size: 2048, type: "application/pdf", status: "ready" },
      ],
      activeDocumentName: "screenshot.png",
    });

    // Verify pdfScale allows zooming below 50% for large images/screenshots
    useAppStore.getState().setPdfScale(0.2);
    expect(useAppStore.getState().pdfScale).toBe(0.2);

    vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
      if (init?.body && typeof init.body === "string") {
        requestBodies.push(JSON.parse(init.body));
      }
      return {
        ok: true,
        body: buildSseStream([
          { event: "token", data: { text: "Answer scoped cleanly." } },
          { event: "done", data: {} },
        ]),
      } as unknown as Response;
    });

    render(<ChatPanel />);

    expect(screen.getByText("screenshot.png")).toBeInTheDocument();
    const input = screen.getByPlaceholderText(/Ask about screenshot\.png/i);
    await user.type(input, "Summarize this image{enter}");

    await waitFor(() => {
      expect(requestBodies).toHaveLength(1);
      expect(requestBodies[0].active_files).toEqual(["screenshot.png"]);
    });

    // Toggle scope to All (2) documents
    await user.click(screen.getByRole("button", { name: /^All \(2\)$/i }));
    const broadInput = screen.getByPlaceholderText(/Ask a question about the document/i);
    await user.type(broadInput, "Compare both files{enter}");

    await waitFor(() => {
      expect(requestBodies).toHaveLength(2);
      expect(requestBodies[1].active_files).toBeUndefined();
    });
  });
});
