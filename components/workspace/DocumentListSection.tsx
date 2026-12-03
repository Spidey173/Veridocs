"use client";

import type React from "react";
import {
  FileText,
  Trash2,
  Loader2,
  Plus,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
} from "lucide-react";
import type { UploadedFile } from "@/lib/store";

export interface DocumentListSectionProps {
  files: UploadedFile[];
  activeDocumentName: string | null;
  isUploading: boolean;
  onAddClick: () => void;
  onSelectDocument: (name: string) => void;
  onRetryFile: (e: React.MouseEvent, file: UploadedFile) => void;
  onDeleteFile: (e: React.MouseEvent, docName: string) => void;
}

function StatusBadge({
  file,
  onRetryFile,
}: {
  file: UploadedFile;
  onRetryFile: (e: React.MouseEvent, file: UploadedFile) => void;
}) {
  if (file.status === "ready") {
    return (
      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono-data bg-emerald-500/10 text-emerald-500 border border-emerald-500/20">
        <CheckCircle2 className="w-2.5 h-2.5" />
        <span>Ready</span>
      </span>
    );
  }

  if (file.status === "failed") {
    return (
      <div className="flex items-center gap-1">
        <span
          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono-data bg-rose-500/10 text-rose-500 border border-rose-500/20"
          title={file.error}
        >
          <AlertTriangle className="w-2.5 h-2.5" />
          <span>Failed</span>
        </span>
        <button
          type="button"
          onClick={(e) => onRetryFile(e, file)}
          className="p-1 text-[var(--color-accent)] hover:bg-[var(--bg-subtle)] rounded transition-colors"
          title="Retry processing"
        >
          <RefreshCw className="w-2.5 h-2.5" />
        </button>
      </div>
    );
  }

  if (file.status) {
    const stageLabels: Record<string, string> = {
      queued: "Queued",
      parsing: "Parsing...",
      ocr: "OCR Check...",
      chunking: "Chunking...",
      embedding: "Embedding...",
    };
    return (
      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono-data bg-[var(--color-accent-subtle)] text-[var(--color-accent)] border border-[var(--color-accent-border)]">
        <Loader2 className="w-2.5 h-2.5 animate-spin" />
        <span>{stageLabels[file.status] || file.status}</span>
      </span>
    );
  }

  return null;
}

export default function DocumentListSection({
  files,
  activeDocumentName,
  isUploading,
  onAddClick,
  onSelectDocument,
  onRetryFile,
  onDeleteFile,
}: DocumentListSectionProps) {
  return (
    <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
      <button
        type="button"
        onClick={onAddClick}
        disabled={isUploading}
        className="w-full flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md border border-dashed border-[var(--border-default)] hover:border-[var(--color-accent)] bg-[var(--bg-canvas)] hover:bg-[var(--color-accent-subtle)] text-[var(--text-secondary)] hover:text-[var(--color-accent)] text-[11px] font-medium transition-colors"
        title="Add PDF, DOCX, DOC, TXT, or Scanned Image"
      >
        <Plus className="w-3.5 h-3.5" />
        <span>Add Document</span>
      </button>

      {files.length === 0 ? (
        <div className="p-4 text-center text-xs text-[var(--text-muted)]">
          <p>No documents in workspace.</p>
        </div>
      ) : (
        files.map((file) => {
          const isActive = file.name === activeDocumentName;
          return (
            <div
              key={file.name}
              role="button"
              tabIndex={0}
              onClick={() => onSelectDocument(file.name)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelectDocument(file.name);
                }
              }}
              className={`w-full flex flex-col p-2 rounded cursor-pointer text-xs transition-colors group space-y-1.5 ${
                isActive
                  ? "bg-[var(--color-accent-subtle)] border border-[var(--color-accent-border)] text-[var(--color-accent)] font-medium"
                  : "hover:bg-[var(--bg-subtle)] text-[var(--text-secondary)] border border-transparent"
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 truncate min-w-0">
                  <FileText className="w-3.5 h-3.5 shrink-0" />
                  <span className="truncate font-semibold text-[11.5px]">{file.name}</span>
                </div>

                <button
                  type="button"
                  onClick={(e) => onDeleteFile(e, file.name)}
                  aria-label={`Remove ${file.name}`}
                  className="opacity-0 group-hover:opacity-100 focus:opacity-100 p-1 rounded hover:text-red-500 transition-opacity ml-1"
                  title="Remove document"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>

              <div className="flex items-center justify-between text-[10px] font-mono-data text-[var(--text-muted)]">
                <div className="flex items-center gap-1.5">
                  {file.extractionMethod && (
                    <span className="px-1 py-0.2 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)]">
                      {file.extractionMethod === "ocr" ? "OCR" : "Text"}
                    </span>
                  )}
                  {file.ocrConfidence !== undefined && file.ocrConfidence !== null && (
                    <span>{Math.round(file.ocrConfidence * 100)}% conf</span>
                  )}
                  {file.pages && <span>{file.pages} p.</span>}
                  {file.doc_type && (
                    <span className="px-1 py-0.2 rounded bg-primary/10 text-primary capitalize font-medium">
                      {file.doc_type}
                    </span>
                  )}
                </div>

                <StatusBadge file={file} onRetryFile={onRetryFile} />
              </div>
            </div>
          );
        })
      )}
    </div>
  );
}
