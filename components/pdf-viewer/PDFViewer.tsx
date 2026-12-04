"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import {
  ChevronLeft,
  ChevronRight,
  ZoomIn,
  ZoomOut,
  Maximize2,
  FileText,
  Loader2,
} from "lucide-react";
import type * as PdfJsTypes from "pdfjs-dist";
import { useAppStore } from "@/lib/store";
import { fetchPdfBlobUrl, fetchDocumentTextPages, type TextViewerPage } from "@/lib/api";

type PDFDocumentProxy = PdfJsTypes.PDFDocumentProxy & { destroy?: () => Promise<void> };
type PDFPageProxy = PdfJsTypes.PDFPageProxy;
type PdfJsModule = typeof import("pdfjs-dist");

export default function PDFViewer() {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const renderTaskRef = useRef<PdfJsTypes.RenderTask | null>(null);
  const renderSeqRef = useRef(0);
  const autoFitRef = useRef(true);

  const {
    sessionId,
    activeDocumentName,
    currentPage,
    totalPages,
    pdfScale,
    highlightedCitation,
    setCurrentPage,
    setTotalPages,
    setPdfScale,
    highlightCitation,
  } = useAppStore();

  const isImageDoc = /\.(png|jpe?g|tiff?)$/i.test(activeDocumentName || "");

  const computeFitScale = useCallback(
    async (doc: PDFDocumentProxy, pageNum: number, fitHeightToo: boolean) => {
      const container = containerRef.current;
      if (!container || container.clientWidth < 60 || container.clientHeight < 60) return null;
      const page = await doc.getPage(pageNum);
      const defaultViewport = page.getViewport({ scale: 1.0 });
      const padding = fitHeightToo ? 64 : 48;
      const marginFactor = fitHeightToo ? 0.92 : 1.0;
      const availWidth = Math.max(container.clientWidth - padding, 120) * marginFactor;
      const availHeight = Math.max(container.clientHeight - padding, 120) * marginFactor;
      if (defaultViewport.width <= 0 || defaultViewport.height <= 0) return null;

      const widthScale = availWidth / (defaultViewport.width * 1.35);
      const heightScale = availHeight / (defaultViewport.height * 1.35);
      const shouldFitBoth = fitHeightToo || defaultViewport.width > defaultViewport.height;
      const rawScale = shouldFitBoth ? Math.min(widthScale, heightScale) : widthScale;
      const floored = Math.floor(rawScale * 100) / 100;
      return Math.min(Math.max(floored, 0.1), 2.5);
    },
    []
  );
  const [pdfLib, setPdfLib] = useState<PdfJsModule | null>(null);
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [textPages, setTextPages] = useState<TextViewerPage[] | null>(null);
  const [isLoadingDoc, setIsLoadingDoc] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [rendering, setRendering] = useState(false);

  // Lazy-load PDF.js
  useEffect(() => {
    let isMounted = true;
    async function loadPdfJs() {
      try {
        const lib = await import("pdfjs-dist");
        lib.GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/build/pdf.worker.min.mjs",
          import.meta.url
        ).toString();
        if (isMounted) setPdfLib(lib);
      } catch (err) {
        console.error("Failed to load PDF.js library:", err);
      }
    }
    loadPdfJs();
    return () => {
      isMounted = false;
    };
  }, []);

  // Fetch and load PDF document into PDF.js (or fall back to text viewer for DOCX/TXT without converted PDF)
  useEffect(() => {
    if (!pdfLib || !sessionId || !activeDocumentName) {
      setPdfDoc(null);
      setTextPages(null);
      return;
    }

    let isMounted = true;
    let blobUrlToRevoke: string | null = null;
    let loadedDoc: PDFDocumentProxy | null = null;
    autoFitRef.current = true;
    setIsLoadingDoc(true);
    setErrorMsg(null);
    setTextPages(null);

    const activePdfLib = pdfLib;

    async function loadDocument() {
      const isNativePdf = /\.pdf$/i.test(activeDocumentName || "");
      const isTextOnly = /\.txt$/i.test(activeDocumentName || "");
      try {
        if (isTextOnly) {
          const pages = await fetchDocumentTextPages(sessionId!, activeDocumentName!);
          if (!isMounted) return;
          setPdfDoc(null);
          setTextPages(pages);
          setTotalPages(Math.max(1, pages.length));
          return;
        }

        const currentLocalUrls = useAppStore.getState().localFileUrls;
        const localUrl = isNativePdf ? currentLocalUrls[activeDocumentName!] : null;
        let doc: PDFDocumentProxy | null = null;

        if (localUrl) {
          try {
            doc = await activePdfLib.getDocument({ url: localUrl }).promise;
          } catch {
            // Blob URL may have expired or been revoked; fall back to backend endpoint
            doc = null;
          }
        }

        if (!doc) {
          const fetchedUrl = await fetchPdfBlobUrl(sessionId!, activeDocumentName!);
          blobUrlToRevoke = fetchedUrl;
          doc = await activePdfLib.getDocument({ url: fetchedUrl }).promise;
        }

        if (!isMounted) {
          if (doc?.destroy) doc.destroy().catch(() => {});
          return;
        }
        loadedDoc = doc;

        // Compute fit scale BEFORE setting pdfDoc so images & wide PDFs fit cleanly without overflowing
        try {
          const targetScale = await computeFitScale(doc, 1, isImageDoc);
          if (targetScale !== null) {
            setPdfScale(targetScale);
          }
        } catch { }

        if (!isMounted) return;
        setPdfDoc(doc);
        setTextPages(null);
        setTotalPages(doc.numPages);
      } catch (err: unknown) {
        if (!isMounted) return;
        // Fallback to text viewer for Word docs / non-PDFs when LibreOffice PDF conversion is unavailable
        try {
          const pages = await fetchDocumentTextPages(sessionId!, activeDocumentName!);
          if (!isMounted) return;
          setPdfDoc(null);
          setTextPages(pages);
          setTotalPages(Math.max(1, pages.length));
          setErrorMsg(null);
        } catch {
          console.error("PDF load error:", err);
          setErrorMsg("Failed to render document.");
          setPdfDoc(null);
        }
      } finally {
        if (isMounted) setIsLoadingDoc(false);
      }
    }

    loadDocument();

    return () => {
      isMounted = false;
      if (loadedDoc?.destroy) {
        loadedDoc.destroy().catch(() => {});
      }
      if (blobUrlToRevoke) {
        URL.revokeObjectURL(blobUrlToRevoke);
      }
    };
  }, [pdfLib, sessionId, activeDocumentName, isImageDoc, computeFitScale, setTotalPages, setPdfScale]);

  // Render active page on canvas without collapsing or racing on rapid zoom
  const renderPage = useCallback(
    async (pageNumber: number) => {
      if (!pdfDoc || !canvasRef.current) return;
      const seq = ++renderSeqRef.current;

      if (renderTaskRef.current) {
        try {
          renderTaskRef.current.cancel();
          await renderTaskRef.current.promise.catch(() => {});
        } catch { }
        renderTaskRef.current = null;
      }

      if (seq !== renderSeqRef.current || !canvasRef.current) return;
      setRendering(true);
      try {
        const page: PDFPageProxy = await pdfDoc.getPage(pageNumber);
        const canvas = canvasRef.current;
        if (!canvas || seq !== renderSeqRef.current) return;

        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const cssViewport = page.getViewport({ scale: pdfScale * 1.35 });
        const pixelViewport = page.getViewport({ scale: pdfScale * 1.35 * dpr });
        const context = canvas.getContext("2d");
        if (!context) return;

        canvas.width = Math.floor(pixelViewport.width);
        canvas.height = Math.floor(pixelViewport.height);
        canvas.style.width = `${Math.floor(cssViewport.width)}px`;
        canvas.style.height = `${Math.floor(cssViewport.height)}px`;

        const renderContext = {
          canvas: canvasRef.current,
          canvasContext: context,
          viewport: pixelViewport,
        };

        const renderTask = page.render(renderContext);
        renderTaskRef.current = renderTask;
        await renderTask.promise;
      } catch (err: unknown) {
        const errName = err && typeof err === "object" && "name" in err ? (err as { name?: string }).name : undefined;
        if (errName !== "RenderingCancelledException") {
          console.error("Canvas render error:", err);
        }
      } finally {
        if (seq === renderSeqRef.current) {
          setRendering(false);
        }
      }
    },
    [pdfDoc, pdfScale]
  );

  useEffect(() => {
    if (pdfDoc && currentPage) {
      renderPage(currentPage);
    }
  }, [pdfDoc, currentPage, pdfScale, renderPage]);

  // Touchpad pinch-to-zoom (Ctrl/Meta + wheel) inside PDF viewer
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        autoFitRef.current = false;
        const factor = Math.exp(-e.deltaY * 0.006);
        const current = useAppStore.getState().pdfScale;
        const next = Math.min(Math.max(current * factor, 0.1), 3.0);
        setPdfScale(Number(next.toFixed(2)));
      }
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [setPdfScale]);

  // Keep auto-fitted pages/images sized properly when sidebars or viewport resize
  useEffect(() => {
    const el = containerRef.current;
    if (!el || !pdfDoc || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (!autoFitRef.current) return;
      computeFitScale(pdfDoc, currentPage || 1, isImageDoc)
        .then((next) => {
          if (next !== null && autoFitRef.current) {
            setPdfScale(next);
          }
        })
        .catch(() => {});
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [pdfDoc, currentPage, isImageDoc, computeFitScale, setPdfScale]);

  const goToPage = (p: number) => {
    const target = Math.max(1, Math.min(p, totalPages));
    setCurrentPage(target);
  };

  const zoomIn = () => {
    autoFitRef.current = false;
    const step = pdfScale < 0.4 ? 0.05 : 0.15;
    setPdfScale(Number(Math.min(pdfScale + step, 3.0).toFixed(2)));
  };
  const zoomOut = () => {
    autoFitRef.current = false;
    const step = pdfScale <= 0.4 ? 0.05 : 0.15;
    setPdfScale(Number(Math.max(pdfScale - step, 0.1).toFixed(2)));
  };
  const fitWidth = useCallback(async () => {
    if (!pdfDoc || !containerRef.current) return;
    autoFitRef.current = true;
    try {
      const targetScale = await computeFitScale(pdfDoc, currentPage || 1, isImageDoc);
      if (targetScale !== null) {
        setPdfScale(targetScale);
      }
    } catch { }
  }, [pdfDoc, currentPage, isImageDoc, computeFitScale, setPdfScale]);

  return (
    <div className="h-full flex flex-col bg-[var(--bg-canvas)] select-none overflow-hidden">
      {/* Control Toolbar */}
      <div className="h-10 px-3 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] flex items-center justify-between text-xs font-mono-data shrink-0">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={currentPage <= 1 || (!pdfDoc && !textPages)}
            onClick={() => goToPage(currentPage - 1)}
            className="p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 transition-colors"
            title="Previous page"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>

          <span className="text-[11px] text-[var(--text-secondary)] px-1">
            Page {(pdfDoc || textPages) ? currentPage : 0} of {(pdfDoc || textPages) ? totalPages : 0}
          </span>

          <button
            type="button"
            disabled={currentPage >= totalPages || (!pdfDoc && !textPages)}
            onClick={() => goToPage(currentPage + 1)}
            className="p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 transition-colors"
            title="Next page"
          >
            <ChevronRight className="w-4 h-4" />
          </button>

          {textPages && !pdfDoc && (
            <span className="ml-2 px-1.5 py-0.5 rounded text-[10px] bg-[var(--bg-subtle)] text-[var(--text-muted)] border border-[var(--border-subtle)]">
              Text Viewer
            </span>
          )}
        </div>

        {/* Zoom Controls */}
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={!pdfDoc}
            onClick={zoomOut}
            className="p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 transition-colors"
            title="Zoom out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>

          <span className="text-[10px] text-[var(--text-muted)] w-10 text-center font-mono-data">
            {Math.round(pdfScale * 100)}%
          </span>

          <button
            type="button"
            disabled={!pdfDoc}
            onClick={zoomIn}
            className="p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 transition-colors"
            title="Zoom in"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            disabled={!pdfDoc}
            onClick={fitWidth}
            className="p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] disabled:opacity-40 transition-colors ml-1"
            title={isImageDoc ? "Fit image to viewer" : "Fit to width"}
          >
            <Maximize2 className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* PDF Stage: w-fit min-w-full prevents flex negative coordinate clipping */}
      <div
        ref={containerRef}
        className="flex-1 overflow-auto bg-[var(--bg-canvas)] p-6 relative touch-pan-x touch-pan-y"
      >
        <div className="w-fit min-w-full min-h-full flex flex-col items-center my-auto">
          {isLoadingDoc ? (
            <div className="flex flex-col items-center justify-center gap-2 p-8 text-center text-xs text-[var(--text-muted)] m-auto">
              <Loader2 className="w-6 h-6 text-[var(--color-accent)] animate-spin" />
              <span>Loading {activeDocumentName}...</span>
            </div>
          ) : errorMsg ? (
            <div className="p-6 text-center text-xs text-red-500 max-w-sm m-auto">
              <p className="font-semibold mb-1">Rendering Error</p>
              <p>{errorMsg}</p>
            </div>
          ) : pdfDoc ? (
            <div className="relative shadow-md border border-[var(--border-default)] rounded bg-white my-auto">
              <canvas ref={canvasRef} className="block" />
              {rendering && (
                <div className="absolute inset-0 bg-white/40 flex items-center justify-center">
                  <Loader2 className="w-5 h-5 text-[var(--color-accent)] animate-spin" />
                </div>
              )}
              {highlightedCitation && highlightedCitation.page === currentPage && (
                <div className="absolute top-3 right-3 bg-[var(--color-accent)] text-white text-[10px] font-mono-data font-semibold px-2 py-0.5 rounded shadow">
                  Citation on Page {currentPage}
                </div>
              )}
            </div>
          ) : textPages && textPages.length > 0 ? (
            <div className="w-full max-w-2xl bg-[var(--bg-surface)] border border-[var(--border-default)] rounded-lg shadow-md p-6 my-2 space-y-3">
              <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-2 text-xs font-mono-data text-[var(--text-muted)]">
                <span>{activeDocumentName}</span>
                <span>Page {currentPage} / {textPages.length}</span>
              </div>
              <div className="text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap font-serif-doc">
                {(textPages.find((p) => p.page_number === currentPage) || textPages[currentPage - 1] || textPages[0])?.text || ""}
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center justify-center p-8 text-center max-w-xs text-[var(--text-muted)] m-auto">
              <FileText className="w-10 h-10 text-[var(--text-muted)] mb-3 opacity-60" />
              <p className="text-sm font-semibold text-[var(--text-primary)] mb-1">
                {activeDocumentName ? activeDocumentName : "No Document Loaded"}
              </p>
              <p className="text-xs">
                Upload a PDF or select a document from the left sidebar to view pages and citations.
              </p>
            </div>
          )}
        </div>

        {/* Floating Citation Excerpt Preview */}
        {highlightedCitation && highlightedCitation.page === currentPage && highlightedCitation.highlighted_text && (
          <div className="sticky bottom-0 mx-auto max-w-xl bg-[var(--bg-surface)]/95 backdrop-blur border border-[var(--color-accent)] rounded-lg p-3 shadow-xl text-xs z-10 animate-in fade-in slide-in-from-bottom-2">
            <div className="flex items-center justify-between text-[11px] font-mono-data font-semibold text-[var(--color-accent)] mb-1">
              <span className="truncate">
                Cited Passage{highlightedCitation.section_path ? ` · ${highlightedCitation.section_path}` : ""} · p.{currentPage}
              </span>
              <button
                type="button"
                onClick={() => highlightCitation(null)}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)] px-1"
                title="Dismiss highlight"
              >
                ✕
              </button>
            </div>
            <p className="text-[var(--text-primary)] line-clamp-3 leading-relaxed italic text-[11.5px]">
              &ldquo;{highlightedCitation.highlighted_text}&rdquo;
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
