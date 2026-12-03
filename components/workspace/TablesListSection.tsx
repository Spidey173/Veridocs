"use client";

import { Loader2, Table as TableIcon } from "lucide-react";
import type { ExtractedTable } from "@/lib/api";

export interface TablesListSectionProps {
  loading: boolean;
  tables: ExtractedTable[];
  activeDocumentName: string | null;
}

export default function TablesListSection({
  loading,
  tables,
  activeDocumentName,
}: TablesListSectionProps) {
  return (
    <div className="flex-1 overflow-y-auto p-2 space-y-3">
      {loading ? (
        <div className="p-4 text-center text-xs text-[var(--text-muted)] flex items-center justify-center gap-2">
          <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--color-accent)]" />
          <span>Loading extracted tables...</span>
        </div>
      ) : tables.length === 0 ? (
        <div className="p-4 text-center text-xs text-[var(--text-muted)] space-y-1">
          <p className="font-semibold text-[var(--text-primary)]">No Tables Detected</p>
          <p className="text-[11px]">
            {activeDocumentName
              ? `No tabular data extracted from ${activeDocumentName}.`
              : "Select a document to inspect its extracted tables."}
          </p>
        </div>
      ) : (
        tables.map((table, tIdx) => (
          <div
            key={table.id || tIdx}
            className="border border-[var(--border-subtle)] rounded bg-[var(--bg-surface)] p-2.5 space-y-2 text-xs"
          >
            <div className="flex items-center justify-between font-mono-data text-[10.5px] text-[var(--text-secondary)] border-b border-[var(--border-subtle)] pb-1.5">
              <span className="font-semibold flex items-center gap-1">
                <TableIcon className="w-3 h-3 text-[var(--color-accent)]" />
                <span>Table {tIdx + 1}</span>
              </span>
              <span className="text-[var(--color-accent)]">Page {table.page_number}</span>
            </div>

            {table.json?.rows && table.json.rows.length > 0 ? (
              <div className="overflow-x-auto border border-[var(--border-subtle)] rounded max-h-48">
                <table className="w-full text-left text-[11px] border-collapse font-sans">
                  {table.json.headers && table.json.headers.length > 0 && (
                    <thead className="bg-[var(--bg-subtle)] border-b border-[var(--border-subtle)] font-semibold text-[var(--text-primary)]">
                      <tr>
                        {table.json.headers.map((h, hIdx) => (
                          <th
                            key={hIdx}
                            className="px-2 py-1 font-medium border-r border-[var(--border-subtle)] last:border-0"
                          >
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                  )}
                  <tbody>
                    {table.json.rows.map((row, rIdx) => (
                      <tr
                        key={rIdx}
                        className="border-b border-[var(--border-subtle)] last:border-0 hover:bg-[var(--bg-subtle)]/50"
                      >
                        {row.map((cell, cIdx) => (
                          <td
                            key={cIdx}
                            className="px-2 py-1 text-[var(--text-secondary)] border-r border-[var(--border-subtle)] last:border-0 truncate max-w-[120px]"
                          >
                            {cell}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <pre className="p-2 rounded bg-[var(--bg-canvas)] text-[10px] font-mono overflow-x-auto whitespace-pre-wrap">
                {table.markdown}
              </pre>
            )}
          </div>
        ))
      )}
    </div>
  );
}
