"use client";

import { useAppStore } from "@/lib/store";
import {
  FileText,
  Table as TableIcon,
  Tag,
  FileSpreadsheet,
  GitCompare,
  ShieldAlert,
  Network,
  Sparkles,
  FileBarChart,
  ChevronDown,
} from "lucide-react";
import {
  uploadDocumentAsync,
  subscribeDocumentStatus,
  deleteDocument,
  getSessionInfo,
  fetchDocumentTables,
  fetchDocumentEntities,
  fetchDocumentExtraction,
  retryDocumentProcessing,
  type ExtractedTable,
} from "@/lib/api";
import { useRef, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import type { UploadedFile } from "@/lib/store";
import DocumentListSection from "./DocumentListSection";
import TablesListSection from "./TablesListSection";

const EntitiesViewer = dynamic(() => import("./EntitiesViewer"), { ssr: false });
const FieldsViewer = dynamic(() => import("./FieldsViewer"), { ssr: false });
const CompareViewer = dynamic(() => import("./CompareViewer"), { ssr: false });
const FlagsViewer = dynamic(() => import("./FlagsViewer"), { ssr: false });
const GraphViewer = dynamic(() => import("./GraphViewer"), { ssr: false });
const SummaryViewer = dynamic(() => import("./SummaryViewer"), { ssr: false });
const ReportViewer = dynamic(() => import("./ReportViewer"), { ssr: false });

const SECONDARY_TOOLS: Array<{
  id: "tables" | "entities" | "fields" | "flags" | "compare" | "graph";
  label: string;
  desc: string;
  icon: typeof TableIcon;
}> = [
  { id: "tables", label: "Tables", desc: "Extracted tables & CSV data", icon: TableIcon },
  { id: "entities", label: "Entities", desc: "People, orgs, dates & amounts", icon: Tag },
  { id: "fields", label: "Fields", desc: "Structured contract/resume fields", icon: FileSpreadsheet },
  { id: "flags", label: "Flags", desc: "Risks & anomalies detected", icon: ShieldAlert },
  { id: "compare", label: "Compare", desc: "Diff clauses across 2 documents", icon: GitCompare },
  { id: "graph", label: "Graph", desc: "Entity & clause relationship map", icon: Network },
];

export default function FileManager() {
  const {
    sessionId,
    files,
    activeDocumentName,
    isUploading,
    documentTables,
    activeSidebarTab,
    setActiveSidebarTab,
    setDocumentTables,
    documentEntities,
    documentExtractions,
    setDocumentEntities,
    setDocumentExtraction,
    setActiveDocument,
    setSession,
    updateFile,
    setUploading,
    setUploadProgress,
    setLocalFileUrls,
  } = useAppStore();

  const fileInputRef = useRef<HTMLInputElement>(null);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [loadingTables, setLoadingTables] = useState(false);

  const activeSecondaryTool = SECONDARY_TOOLS.find((t) => t.id === activeSidebarTab);
  const activeFile = files.find((f) => f.name === activeDocumentName) || files[0];
  const activeDocId = activeFile?.documentId;
  const currentTables: ExtractedTable[] = (activeDocId && documentTables[activeDocId]) || [];

  // Hydrate missing documentId/status/doc_type for legacy DropZone or restored sessions
  useEffect(() => {
    if (!sessionId || isUploading || files.length === 0) return;
    if (!files.some((f) => !f.documentId || !f.status)) return;

    let cancelled = false;
    getSessionInfo(sessionId)
      .then((info) => {
        if (cancelled || !info.documents || info.documents.length === 0) return;
        const current = useAppStore.getState().files;
        for (const docMeta of info.documents) {
          const existing = current.find((f) => f.name === docMeta.filename);
          const resolvedId = docMeta.document_id || docMeta.id;
          if (existing && (!existing.documentId || !existing.status)) {
            updateFile(docMeta.filename, {
              documentId: resolvedId,
              status: docMeta.status || "ready",
              pages: docMeta.page_count ?? existing.pages,
              doc_type: docMeta.doc_type ?? existing.doc_type,
            });
          }
        }
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [sessionId, files, isUploading, updateFile]);

  // Fetch tables, entities, or fields when switching tabs or selecting document
  useEffect(() => {
    if (!activeDocId) return;

    if (activeSidebarTab === "tables" && !documentTables[activeDocId]) {
      setLoadingTables(true);
      fetchDocumentTables(activeDocId)
        .then((tabs) => setDocumentTables(activeDocId, tabs))
        .finally(() => setLoadingTables(false));
    } else if (activeSidebarTab === "entities" && !documentEntities[activeDocId]) {
      fetchDocumentEntities(activeDocId).then((ents) => setDocumentEntities(activeDocId, ents));
    } else if (activeSidebarTab === "fields" && !documentExtractions[activeDocId]) {
      fetchDocumentExtraction(activeDocId).then((ext) => {
        if (ext) setDocumentExtraction(activeDocId, ext);
      });
    }
  }, [
    activeDocId,
    activeSidebarTab,
    documentTables,
    documentEntities,
    documentExtractions,
    setDocumentTables,
    setDocumentEntities,
    setDocumentExtraction,
  ]);

  const handleAddFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files || e.target.files.length === 0) return;
    const acceptedFiles = Array.from(e.target.files);

    setUploading(true);
    setUploadProgress(15);

    try {
      const existingLocalUrls = useAppStore.getState().localFileUrls;
      const blobUrls: Record<string, string> = { ...existingLocalUrls };
      acceptedFiles.forEach((f) => {
        blobUrls[f.name] = URL.createObjectURL(f);
      });
      setLocalFileUrls(blobUrls);

      const targetSessionId = sessionId || `session-${Date.now()}`;

      for (const f of acceptedFiles) {
        const initialFile: UploadedFile = {
          name: f.name,
          size: f.size,
          type: f.type,
          status: "queued",
        };

        const currentFiles = useAppStore.getState().files;
        const merged = [...currentFiles.filter((x) => x.name !== f.name), initialFile];
        useAppStore.setState({
          sessionId: targetSessionId,
          files: merged,
          activeDocumentName: f.name,
          currentPage: 1,
        });

        try {
          const resp = await uploadDocumentAsync(f, targetSessionId);
          updateFile(f.name, {
            documentId: resp.document_id,
            status: "parsing",
          });

          const unsubscribe = subscribeDocumentStatus(resp.document_id, (ev) => {
            updateFile(f.name, {
              status: ev.status,
              pages: ev.page_count,
              error: ev.error,
            });

            if (ev.status === "ready" || ev.status === "failed") {
              if (ev.status === "ready") {
                fetchDocumentTables(resp.document_id).then((tabs) => {
                  setDocumentTables(resp.document_id, tabs);
                });
                fetchDocumentExtraction(resp.document_id).then((ext) => {
                  if (ext) {
                    setDocumentExtraction(resp.document_id, ext);
                    updateFile(f.name, { doc_type: ext.schema_type });
                  }
                });
              }
              unsubscribe();
            }
          });
        } catch (uploadErr: unknown) {
          updateFile(f.name, {
            status: "failed",
            error: uploadErr instanceof Error ? uploadErr.message : "Upload failed",
          });
        }
      }

      setUploading(false);
    } catch (err) {
      console.error("Upload error:", err);
      setUploading(false);
    } finally {
      e.target.value = "";
    }
  };

  const handleRetry = async (e: React.MouseEvent, file: UploadedFile) => {
    e.stopPropagation();
    if (!file.documentId) return;

    updateFile(file.name, { status: "queued", error: undefined });
    try {
      await retryDocumentProcessing(file.documentId);
      const unsubscribe = subscribeDocumentStatus(file.documentId, (ev) => {
        updateFile(file.name, {
          status: ev.status,
          pages: ev.page_count,
          error: ev.error,
        });
        if (ev.status === "ready" || ev.status === "failed") {
          unsubscribe();
        }
      });
    } catch (err: unknown) {
      updateFile(file.name, { status: "failed", error: err instanceof Error ? err.message : "Retry failed" });
    }
  };

  const handleDeleteFile = async (e: React.MouseEvent, docName: string) => {
    e.stopPropagation();
    if (!sessionId) return;
    try {
      await deleteDocument(sessionId, docName);
      const remaining = files.filter((f) => f.name !== docName);
      setSession(sessionId, remaining);
      if (activeDocumentName === docName) {
        setActiveDocument(remaining[0]?.name || null);
      }
    } catch (err) {
      console.error("Delete document error:", err);
    }
  };

  return (
    <div className="w-full h-full flex flex-col bg-[var(--bg-surface)] text-[var(--text-primary)] select-none">
      {/* Clean Top Bar: 4 Evenly-Spaced Tabs (Zero Overlap) */}
      <div className="h-10 px-1.5 border-b border-[var(--border-subtle)] flex items-center gap-1 shrink-0 bg-[var(--bg-canvas)] relative">
        <button
          type="button"
          onClick={() => {
            setActiveSidebarTab("documents");
            setToolsOpen(false);
          }}
          className={`flex-1 min-w-0 flex items-center justify-center gap-1 px-1.5 py-1 rounded text-[11px] font-medium transition-colors truncate ${
            activeSidebarTab === "documents"
              ? "bg-[var(--bg-surface)] text-[var(--color-accent)] font-semibold shadow-sm"
              : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          }`}
        >
          <FileText className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">Files ({files.length})</span>
        </button>

        <button
          type="button"
          onClick={() => {
            setActiveSidebarTab("summary");
            setToolsOpen(false);
          }}
          className={`flex-1 min-w-0 flex items-center justify-center gap-1 px-1.5 py-1 rounded text-[11px] font-medium transition-colors truncate ${
            activeSidebarTab === "summary"
              ? "bg-[var(--bg-surface)] text-[var(--color-accent)] font-semibold shadow-sm"
              : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          }`}
        >
          <Sparkles className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">Summary</span>
        </button>

        <button
          type="button"
          onClick={() => {
            setActiveSidebarTab("report");
            setToolsOpen(false);
          }}
          className={`flex-1 min-w-0 flex items-center justify-center gap-1 px-1.5 py-1 rounded text-[11px] font-medium transition-colors truncate ${
            activeSidebarTab === "report"
              ? "bg-[var(--bg-surface)] text-[var(--color-accent)] font-semibold shadow-sm"
              : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          }`}
        >
          <FileBarChart className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">Report</span>
        </button>

        <button
          type="button"
          onClick={() => setToolsOpen((o) => !o)}
          className={`flex-1 min-w-0 flex items-center justify-center gap-0.5 px-1.5 py-1 rounded text-[11px] font-medium transition-colors truncate ${
            activeSecondaryTool
              ? "bg-[var(--bg-surface)] text-[var(--color-accent)] font-semibold shadow-sm"
              : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          }`}
          title="More document analysis tools"
        >
          <span className="truncate">{activeSecondaryTool ? activeSecondaryTool.label : "Tools"}</span>
          <ChevronDown className="w-3 h-3 shrink-0" />
        </button>

        {toolsOpen && (
          <div className="absolute right-1.5 top-11 z-40 w-60 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] shadow-xl p-1.5 space-y-0.5">
            {SECONDARY_TOOLS.map((tool) => {
              const Icon = tool.icon;
              const isActive = activeSidebarTab === tool.id;
              return (
                <button
                  key={tool.id}
                  type="button"
                  onClick={() => {
                    setActiveSidebarTab(tool.id);
                    setToolsOpen(false);
                  }}
                  className={`w-full flex items-start gap-2 px-2.5 py-1.5 rounded-md text-left transition-colors ${
                    isActive
                      ? "bg-[var(--color-accent-subtle)] text-[var(--color-accent)]"
                      : "hover:bg-[var(--bg-subtle)] text-[var(--text-primary)]"
                  }`}
                >
                  <Icon className="w-3.5 h-3.5 mt-0.5 shrink-0" />
                  <div className="min-w-0">
                    <div className="text-[11px] font-medium leading-tight">
                      {tool.label}
                      {tool.id === "tables" && currentTables.length > 0 ? ` (${currentTables.length})` : ""}
                    </div>
                    <div className="text-[10px] text-[var(--text-muted)] leading-tight truncate">
                      {tool.desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.docx,.doc,.txt,.png,.jpg,.jpeg,.tiff,.tif"
          multiple
          onChange={handleAddFile}
          className="hidden"
        />
      </div>

      {/* Tab 1: Documents */}
      {activeSidebarTab === "documents" && (
        <DocumentListSection
          files={files}
          activeDocumentName={activeDocumentName}
          isUploading={isUploading}
          onAddClick={() => fileInputRef.current?.click()}
          onSelectDocument={setActiveDocument}
          onRetryFile={handleRetry}
          onDeleteFile={handleDeleteFile}
        />
      )}

      {/* Tab 2: Tables */}
      {activeSidebarTab === "tables" && (
        <TablesListSection
          loading={loadingTables}
          tables={currentTables}
          activeDocumentName={activeDocumentName}
        />
      )}

      {/* Tab 3: Entities */}
      {activeSidebarTab === "entities" && (
        <div className="flex-1 overflow-y-auto">
          <EntitiesViewer entities={(activeDocId && documentEntities[activeDocId]) || []} />
        </div>
      )}

      {/* Tab 4: Fields */}
      {activeSidebarTab === "fields" && (
        <div className="flex-1 overflow-y-auto">
          <FieldsViewer
            documentId={activeDocId || ""}
            extraction={(activeDocId && documentExtractions[activeDocId]) || null}
            currentDocType={activeFile?.doc_type}
          />
        </div>
      )}

      {/* Tab 4b: Summary */}
      {activeSidebarTab === "summary" && (
        <div className="flex-1 overflow-y-auto">
          <SummaryViewer documentId={activeDocId || ""} />
        </div>
      )}

      {/* Tab 4c: Report */}
      {activeSidebarTab === "report" && (
        <div className="flex-1 overflow-y-auto">
          <ReportViewer documentId={activeDocId || ""} />
        </div>
      )}

      {/* Tab 5: Compare */}
      {activeSidebarTab === "compare" && (
        <div className="flex-1 overflow-y-auto">
          <CompareViewer />
        </div>
      )}

      {/* Tab 6: Flags */}
      {activeSidebarTab === "flags" && (
        <div className="flex-1 overflow-y-auto">
          <FlagsViewer documentId={activeDocId || ""} />
        </div>
      )}

      {/* Tab 7: Graph */}
      {activeSidebarTab === "graph" && (
        <div className="flex-1 overflow-y-auto">
          <GraphViewer documentId={activeDocId || ""} />
        </div>
      )}
    </div>
  );
}
