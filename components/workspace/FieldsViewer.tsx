"use client";

import { useEffect, useState } from "react";
import { useAppStore } from "@/lib/store";
import {
  CheckCircle2,
  HelpCircle,
  ExternalLink,
  Edit2,
  Save,
  ShieldAlert,
  FileSpreadsheet,
  Download,
  Loader2,
} from "lucide-react";
import {
  updateDocumentExtraction,
  overrideDocumentType,
  fetchDocumentGraph,
  type ExtractionResult,
} from "@/lib/api";

interface Props {
  documentId: string;
  extraction: ExtractionResult | null;
  currentDocType?: string;
}

export default function FieldsViewer({ documentId, extraction, currentDocType }: Props) {
  const {
    setCurrentPage,
    updateExtractionUserEdit,
    setDocumentExtraction,
    setDocumentGraph,
    updateFile,
    activeDocumentName,
  } = useAppStore();
  const [editingField, setEditingField] = useState<string | null>(null);
  const [editValue, setEditValue] = useState<string>("");
  const [isSaving, setIsSaving] = useState(false);
  const [isReextracting, setIsReextracting] = useState(false);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const [typeError, setTypeError] = useState<string | null>(null);
  const [docTypeSelector, setDocTypeSelector] = useState<string>(extraction?.schema_type || currentDocType || "other");

  useEffect(() => {
    setDocTypeSelector(extraction?.schema_type || currentDocType || "other");
  }, [documentId, currentDocType, extraction?.schema_type]);

  const fields = extraction?.fields || {};
  const userEdits = extraction?.user_edits || {};
  const verifiedRatio = extraction?.verified_ratio ?? 0;

  const handleDocTypeChange = async (newType: string) => {
    setDocTypeSelector(newType);
    setIsReextracting(true);
    setTypeError(null);
    setStatusNote(null);
    try {
      const res = await overrideDocumentType(documentId, newType);
      if (activeDocumentName) {
        updateFile(activeDocumentName, { doc_type: newType });
      }
      if (res.extraction) {
        setDocumentExtraction(documentId, res.extraction);
      }
      fetchDocumentGraph(documentId, 50)
        .then((graph) => setDocumentGraph(documentId, graph))
        .catch(() => {});
      setStatusNote(`Re-extracted as ${newType.replace("_", " ")}`);
    } catch (e) {
      setTypeError(e instanceof Error ? e.message : "Failed to switch document type");
    } finally {
      setIsReextracting(false);
    }
  };

  const handleExportJson = () => {
    const resolvedFields: Record<string, unknown> = {};
    for (const [key, val] of Object.entries(fields)) {
      if (userEdits[key] !== undefined) {
        resolvedFields[key] = userEdits[key];
      } else if (val && typeof val === "object" && "value" in val) {
        resolvedFields[key] = val.value;
      } else {
        resolvedFields[key] = val;
      }
    }
    const payload = {
      document_id: documentId,
      filename: extraction?.filename || activeDocumentName || "document",
      doc_type: docTypeSelector,
      verified_ratio: verifiedRatio,
      fields: resolvedFields,
      user_edits: userEdits,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(extraction?.filename || activeDocumentName || "fields").replace(/\.[^.]+$/, "")}_fields.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleStartEdit = (key: string, currentVal: unknown) => {
    setEditingField(key);
    setEditValue(typeof currentVal === "object" ? JSON.stringify(currentVal) : String(currentVal ?? ""));
  };

  const handleSaveEdit = async (key: string) => {
    setIsSaving(true);
    try {
      updateExtractionUserEdit(documentId, key, editValue);
      await updateDocumentExtraction(documentId, { [key]: editValue });
      setEditingField(null);
      setStatusNote("Saved — applied to Report & JSON export");
    } catch (e) {
      console.error("Failed to save edit:", e);
    } finally {
      setIsSaving(false);
    }
  };

  if (!extraction || Object.keys(fields).length === 0) {
    return (
      <div className="flex flex-col items-center justify-center p-8 text-center text-muted-foreground">
        <FileSpreadsheet className="w-10 h-10 mb-2 opacity-40" />
        <p className="text-sm font-medium">No structured schema extracted</p>
        <p className="text-xs text-muted-foreground mt-1">
          Structured fields and evidence quotes are populated automatically upon ingestion.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4 p-3 text-left">
      {/* Header: Doc Type Selector and Verified Metric */}
      <div className="p-2.5 rounded-lg border border-border bg-card/60 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
            Document Type
          </span>
          <select
            value={docTypeSelector}
            disabled={isReextracting}
            onChange={(e) => handleDocTypeChange(e.target.value)}
            className="text-xs bg-muted border border-border rounded px-2 py-0.5 font-medium text-foreground capitalize focus:outline-none focus:ring-1 focus:ring-primary disabled:opacity-50"
          >
            <option value="invoice">Invoice</option>
            <option value="contract">Contract</option>
            <option value="research_paper">Research Paper</option>
            <option value="resume">Resume</option>
            <option value="other">Other</option>
          </select>
        </div>

        <div className="flex items-center justify-between pt-1 border-t border-border/40 text-xs">
          <span className="text-muted-foreground">Evidence Grounding Ratio:</span>
          <div className="flex items-center gap-2">
            <span className={`font-semibold flex items-center gap-1 ${
              verifiedRatio >= 0.7 ? "text-emerald-500" : "text-amber-500"
            }`}>
              {Math.round(verifiedRatio * 100)}% Verified
            </span>
            <button
              type="button"
              onClick={handleExportJson}
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-muted hover:bg-muted/80 border border-border text-[10px] font-medium text-foreground transition-colors"
              title="Export structured fields (including your edits) as JSON"
            >
              <Download className="w-3 h-3" />
              <span>JSON</span>
            </button>
          </div>
        </div>

        {isReextracting && (
          <div className="flex items-center gap-1.5 text-[11px] text-primary pt-1">
            <Loader2 className="w-3 h-3 animate-spin" />
            <span>Re-extracting fields...</span>
          </div>
        )}
        {typeError && (
          <div className="text-[11px] text-rose-400 pt-1">{typeError}</div>
        )}
        {statusNote && !isReextracting && !typeError && (
          <div className="text-[11px] text-emerald-500 pt-1">{statusNote}</div>
        )}
      </div>

      {/* Field Cards */}
      <div className="space-y-2.5">
        {Object.entries(fields).map(([fieldName, fieldData]) => {
          if (!fieldData || typeof fieldData !== "object") return null;

          // If line items array, render specially
          if (Array.isArray(fieldData)) {
            return (
              <div key={fieldName} className="p-2.5 rounded-lg border border-border bg-card/40 space-y-2">
                <span className="text-xs font-semibold text-foreground capitalize">
                  {fieldName.replace(/_/g, " ")} ({fieldData.length})
                </span>
                <div className="space-y-1.5 pl-2 border-l-2 border-border/60">
                  {fieldData.map((item, idx) => (
                    <div key={idx} className="text-xs text-muted-foreground space-y-0.5">
                      <div className="flex justify-between gap-2">
                        <span className="text-foreground/90 font-medium">
                          {String(item.description || item.value || JSON.stringify(item))}
                        </span>
                        {item.amount !== undefined && (
                          <span className="font-mono text-foreground shrink-0">${item.amount}</span>
                        )}
                        {item.date && (
                          <span className="font-mono text-primary shrink-0">{item.date}</span>
                        )}
                      </div>
                      {item.quote && (
                        <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                          <span className="italic truncate">&quot;{item.quote}&quot;</span>
                          <span className="shrink-0 ml-2">
                            {item.verified ? "✓" : "?"} p.{item.page || 1}
                          </span>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            );
          }

          const rawRecord = fieldData as unknown as Record<string, unknown>;
          let resolvedFieldData = fieldData;
          if (!("value" in rawRecord) && !("quote" in rawRecord)) {
            const entries = Object.entries(rawRecord);
            if (entries.length === 1 && Array.isArray(entries[0][1])) {
              resolvedFieldData = {
                value: entries[0][1]
                  .map((x) => (typeof x === "object" && x !== null && "value" in x ? String((x as { value: unknown }).value) : JSON.stringify(x)))
                  .join("; "),
                page: 1,
                quote: "",
                confidence: 0.75,
                verified: false,
              };
            } else {
              resolvedFieldData = {
                value: entries.map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" · "),
                page: 1,
                quote: "",
                confidence: 0.75,
                verified: false,
              };
            }
          }

          const hasUserEdit = userEdits[fieldName] !== undefined;
          const displayValue = hasUserEdit ? userEdits[fieldName] : resolvedFieldData.value;
          const isVerified = Boolean(resolvedFieldData.verified);
          const hasMathMismatch = Boolean(resolvedFieldData.math_mismatch);
          const quote = resolvedFieldData.quote || "";
          const pageNum = resolvedFieldData.page || 1;

          return (
            <div
              key={fieldName}
              className={`p-2.5 rounded-lg border transition-all ${
                hasMathMismatch
                  ? "border-destructive/60 bg-destructive/5"
                  : isVerified
                  ? "border-border bg-card/40 hover:border-border/80"
                  : "border-amber-500/30 bg-amber-500/5"
              }`}
            >
              {/* Field Label and Verification Badges */}
              <div className="flex items-center justify-between gap-1 mb-1">
                <span className="text-xs font-semibold text-foreground/90 capitalize truncate">
                  {fieldName.replace(/_/g, " ")}
                </span>

                <div className="flex items-center gap-1 shrink-0">
                  {hasMathMismatch && (
                    <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-destructive/15 text-destructive flex items-center gap-0.5">
                      <ShieldAlert className="w-2.5 h-2.5" />
                      Math Mismatch
                    </span>
                  )}
                  {isVerified ? (
                    <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-500 flex items-center gap-0.5">
                      <CheckCircle2 className="w-2.5 h-2.5" />
                      Verified
                    </span>
                  ) : (
                    <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-500 flex items-center gap-0.5">
                      <HelpCircle className="w-2.5 h-2.5" />
                      Unverified
                    </span>
                  )}
                </div>
              </div>

              {/* Field Value with Inline Edit */}
              <div className="flex items-center justify-between gap-2 mt-1">
                {editingField === fieldName ? (
                  <div className="flex items-center gap-1 w-full">
                    <input
                      type="text"
                      value={editValue}
                      onChange={(e) => setEditValue(e.target.value)}
                      className="text-xs bg-background border border-primary rounded px-2 py-1 w-full text-foreground focus:outline-none"
                    />
                    <button
                      onClick={() => handleSaveEdit(fieldName)}
                      disabled={isSaving}
                      className="p-1 rounded bg-primary text-primary-foreground hover:bg-primary/90"
                    >
                      <Save className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ) : (
                  <>
                    <span className="text-xs text-foreground font-medium break-all">
                      {String(displayValue || "—")}
                      {hasUserEdit && (
                        <span className="text-[10px] text-muted-foreground ml-1.5 italic font-normal">
                          (edited)
                        </span>
                      )}
                    </span>
                    <button
                      onClick={() => handleStartEdit(fieldName, displayValue)}
                      className="p-1 text-muted-foreground hover:text-foreground opacity-60 hover:opacity-100 transition-opacity"
                    >
                      <Edit2 className="w-3 h-3" />
                    </button>
                  </>
                )}
              </div>

              {/* Evidence Quote and Jump to Page */}
              {quote && (
                <div
                  onClick={() => setCurrentPage(pageNum)}
                  className="mt-2 p-1.5 rounded bg-muted/60 border border-border/50 text-[11px] text-muted-foreground hover:text-foreground hover:border-primary/40 cursor-pointer transition-colors group"
                >
                  <div className="flex items-center justify-between gap-1 mb-0.5 text-[10px] font-semibold text-primary/80">
                    <span>Evidence (Page {pageNum})</span>
                    <ExternalLink className="w-2.5 h-2.5 opacity-60 group-hover:opacity-100" />
                  </div>
                  <p className="line-clamp-2 italic font-mono text-[10px]">
                    &quot;{quote}&quot;
                  </p>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
