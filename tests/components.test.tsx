import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, it, expect, vi, beforeEach } from "vitest";
import DropZone, {
  MAX_UPLOAD_FILE_SIZE_BYTES,
  formatDropRejectionErrors,
} from "@/components/upload/DropZone";
import ByokKeyModal from "@/components/chat/ByokKeyModal";
import MessageBubble, { formatContentWithCitations } from "@/components/chat/MessageBubble";
import DocumentListSection from "@/components/workspace/DocumentListSection";
import TablesListSection from "@/components/workspace/TablesListSection";
import { useAppStore } from "@/lib/store";

describe("DropZone component & 15MB validation", () => {
  beforeEach(() => {
    useAppStore.setState({
      sessionId: null,
      files: [],
      isUploading: false,
      uploadProgress: 0,
    });
  });

  it("enforces the 15MB upload size limit matching backend and helper text", () => {
    expect(MAX_UPLOAD_FILE_SIZE_BYTES).toBe(15 * 1024 * 1024);

    const html = renderToStaticMarkup(React.createElement(DropZone));
    expect(html).toContain("up to 15MB");
    expect(html).toContain("PDF, DOCX, DOC, TXT, PNG, JPG, and TIFF");
    expect(html).toContain("sample agreement");
  });

  it("formats clear user-facing errors for oversized and unsupported dropped files", () => {
    const tooLargeMsg = formatDropRejectionErrors([
      {
        file: { name: "huge_scan.pdf" },
        errors: [{ code: "file-too-large", message: "File is larger than 15728640 bytes" }],
      },
    ]);
    expect(tooLargeMsg).toContain("huge_scan.pdf");
    expect(tooLargeMsg).toContain("15MB");

    const invalidTypeMsg = formatDropRejectionErrors([
      {
        file: { name: "archive.zip" },
        errors: [{ code: "file-invalid-type", message: "File type must be..." }],
      },
    ]);
    expect(invalidTypeMsg).toContain("archive.zip");
    expect(invalidTypeMsg).toContain("unsupported file format");
  });

  it("handles uploadDocumentAsync success and HTTP error responses cleanly", async () => {
    const { uploadDocumentAsync } = await import("@/lib/api");
    const sampleFile = new File(["hello"], "agreement.pdf", { type: "application/pdf" });

    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        document_id: "doc-99",
        session_id: "sess-99",
        filename: "agreement.pdf",
        status: "queued",
      }),
    });

    const okRes = await uploadDocumentAsync(sampleFile, "sess-99");
    expect(okRes.document_id).toBe("doc-99");
    expect(okRes.status).toBe("queued");
    expect(global.fetch).toHaveBeenCalledWith(
      "/api/documents/upload",
      expect.objectContaining({ method: "POST" })
    );

    global.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ detail: "File exceeds maximum size of 15MB." }),
    });
    await expect(uploadDocumentAsync(sampleFile, "sess-99")).rejects.toThrow(
      "File exceeds maximum size of 15MB."
    );
  });
});

describe("ChatPanel extracted components (ByokKeyModal & MessageBubble)", () => {
  it("renders ByokKeyModal with Clear Key button only when a custom key is active", () => {
    const noop = vi.fn();
    const withoutKeyHtml = renderToStaticMarkup(
      React.createElement(ByokKeyModal, {
        value: "",
        hasCustomKey: false,
        onChange: noop,
        onSave: noop,
        onClear: noop,
        onClose: noop,
      })
    );
    expect(withoutKeyHtml).toContain("Bring Your Own API Key");
    expect(withoutKeyHtml).toContain("Save");
    expect(withoutKeyHtml).not.toContain("Clear Key");

    const withKeyHtml = renderToStaticMarkup(
      React.createElement(ByokKeyModal, {
        value: "sk-test-123",
        hasCustomKey: true,
        onChange: noop,
        onSave: noop,
        onClear: noop,
        onClose: noop,
      })
    );
    expect(withKeyHtml).toContain("Clear Key");
  });

  it("renders MessageBubble with formatted citations, source chips, and action buttons", () => {
    expect(formatContentWithCitations("Due in 30 days 【1】.")).toBe(
      "Due in 30 days [[1]](#citation-1)."
    );

    const noop = vi.fn();
    const html = renderToStaticMarkup(
      React.createElement(MessageBubble, {
        message: {
          id: "ai-1",
          role: "assistant",
          content: "Invoices are payable within 30 days [1].",
          timestamp: "10:00 AM",
          citations: [
            {
              citation_id: 1,
              page: 2,
              source_file: "msa.pdf",
              highlighted_text: "payable within 30 days",
              section_path: "Section 2. Payment",
            },
          ],
          followups: ["What is the late payment penalty?"],
        },
        isLastAssistant: true,
        prevUserMsg: "What are the payment terms?",
        isQuerying: false,
        copiedId: null,
        onCopy: noop,
        onHighlightCitation: noop,
        onOpenKeyModal: noop,
        onRunQuestion: noop,
        onRegenerate: noop,
      })
    );

    expect(html).toContain("Invoices are payable within 30 days");
    expect(html).toContain("msa.pdf");
    expect(html).toContain("Section 2. Payment");
    expect(html).toContain("p.2");
    expect(html).toContain("Copy");
    expect(html).toContain("Regenerate");
    expect(html).toContain("What is the late payment penalty?");
  });
});

describe("FileManager extracted components (DocumentListSection & TablesListSection)", () => {
  it("renders document statuses (Ready, Failed with retry, Parsing) and metadata chips", () => {
    const noop = vi.fn();
    const html = renderToStaticMarkup(
      React.createElement(DocumentListSection, {
        files: [
          {
            name: "contract.pdf",
            size: 12000,
            type: "application/pdf",
            status: "ready",
            pages: 5,
            doc_type: "contract",
            extractionMethod: "text_layer",
          },
          {
            name: "scan.png",
            size: 8000,
            type: "image/png",
            status: "failed",
            error: "OCR engine unavailable",
            extractionMethod: "ocr",
            ocrConfidence: 0.42,
          },
        ],
        activeDocumentName: "contract.pdf",
        isUploading: false,
        onAddClick: noop,
        onSelectDocument: noop,
        onRetryFile: noop,
        onDeleteFile: noop,
      })
    );

    expect(html).toContain("contract.pdf");
    expect(html).toContain("Ready");
    expect(html).toContain("5 p.");
    expect(html).toContain("scan.png");
    expect(html).toContain("Failed");
    expect(html).toContain("Retry processing");
    expect(html).toContain("42% conf");
  });

  it("renders TablesListSection empty state and structured table rows", () => {
    const emptyHtml = renderToStaticMarkup(
      React.createElement(TablesListSection, {
        loading: false,
        tables: [],
        activeDocumentName: "contract.pdf",
      })
    );
    expect(emptyHtml).toContain("No Tables Detected");
    expect(emptyHtml).toContain("contract.pdf");

    const populatedHtml = renderToStaticMarkup(
      React.createElement(TablesListSection, {
        loading: false,
        tables: [
          {
            id: "tbl-1",
            document_id: "doc-1",
            page_number: 3,
            markdown: "| Tier | Price |\n| --- | --- |\n| Pro | $250 |",
            json: { headers: ["Tier", "Price"], rows: [["Pro", "$250"]] },
          },
        ],
        activeDocumentName: "pricing.pdf",
      })
    );
    expect(populatedHtml).toContain("Table 1");
    expect(populatedHtml).toContain("Page 3");
    expect(populatedHtml).toContain("Pro");
    expect(populatedHtml).toContain("$250");
  });
});
