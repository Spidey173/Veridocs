"use client";

import {
  Loader2,
  Bot,
  User,
  Sparkles,
  Key,
  Check,
  Copy,
  RotateCcw,
  FileText,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatMessage } from "@/lib/store";
import type { CitationInfo } from "@/lib/api";
import VerificationDrawer from "./VerificationDrawer";

export function formatContentWithCitations(content: string): string {
  if (!content) return "";
  // Strip raw retrieval markers like 【...】 or convert 【1】 to [1]
  let text = content.replace(/【(\d+)】/g, "[$1]").replace(/【[^】]*】/g, "");
  // Convert [1], [2] to [[1]](#citation-1) for ReactMarkdown anchor component
  text = text.replace(/(?<!\[)\[(\d+)\](?!\()/g, "[[$1]](#citation-$1)");
  return text;
}

export interface MessageBubbleProps {
  message: ChatMessage;
  isLastAssistant: boolean;
  prevUserMsg: string | null;
  isQuerying: boolean;
  copiedId: string | null;
  onCopy: (id: string, text: string) => void;
  onHighlightCitation: (citation: CitationInfo) => void;
  onOpenKeyModal: () => void;
  onRunQuestion: (question: string) => void;
  onRegenerate: (question: string) => void;
}

export default function MessageBubble({
  message: m,
  isLastAssistant,
  prevUserMsg,
  isQuerying,
  copiedId,
  onCopy,
  onHighlightCitation,
  onOpenKeyModal,
  onRunQuestion,
  onRegenerate,
}: MessageBubbleProps) {
  const isNotFound =
    m.content.toLowerCase().includes("not found in the document") ||
    m.content.toLowerCase().includes("couldn't find this in the document");

  return (
    <div
      className={`flex flex-col text-xs leading-relaxed ${
        m.role === "user" ? "items-end" : "items-start"
      }`}
    >
      <div
        className={`max-w-[92%] rounded-lg p-3 ${
          m.role === "user"
            ? "bg-[var(--color-accent)] text-white"
            : "bg-[var(--bg-subtle)] border border-[var(--border-subtle)] text-[var(--text-primary)]"
        }`}
      >
        <div className="flex items-center gap-1.5 mb-1 text-[10px] opacity-75 font-mono-data">
          {m.role === "user" ? (
            <>
              <User className="w-3 h-3" />
              <span>You</span>
            </>
          ) : (
            <>
              <Bot className="w-3 h-3 text-[var(--color-accent)]" />
              <span>Veridocs AI</span>
            </>
          )}
          <span>• {m.timestamp}</span>
        </div>

        {m.content ? (
          <div className="prose prose-sm dark:prose-invert max-w-none break-words text-xs leading-relaxed space-y-2">
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                table: ({ ...props }) => (
                  <div className="overflow-x-auto my-2 border border-[var(--border-subtle)] rounded">
                    <table className="w-full text-left text-xs border-collapse" {...props} />
                  </div>
                ),
                thead: ({ ...props }) => (
                  <thead
                    className="bg-[var(--bg-subtle)] border-b border-[var(--border-subtle)] text-[var(--text-secondary)] font-semibold"
                    {...props}
                  />
                ),
                th: ({ ...props }) => (
                  <th className="px-2.5 py-1.5 font-semibold text-[var(--text-primary)]" {...props} />
                ),
                td: ({ ...props }) => (
                  <td
                    className="px-2.5 py-1.5 border-b border-[var(--border-subtle)] last:border-0"
                    {...props}
                  />
                ),
                ul: ({ ...props }) => <ul className="list-disc pl-4 space-y-1 my-1.5" {...props} />,
                ol: ({ ...props }) => <ol className="list-decimal pl-4 space-y-1 my-1.5" {...props} />,
                li: ({ ...props }) => <li className="leading-relaxed" {...props} />,
                strong: ({ ...props }) => (
                  <strong className="font-semibold text-[var(--text-primary)]" {...props} />
                ),
                code: ({ className, children, ...props }) => {
                  const isInline = !className && !String(children).includes("\n");
                  return isInline ? (
                    <code
                      className="px-1 py-0.5 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)] font-mono text-[11px] text-[var(--color-accent)]"
                      {...props}
                    >
                      {children}
                    </code>
                  ) : (
                    <pre className="p-2.5 my-2 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)] font-mono text-[11px] overflow-x-auto">
                      <code className={className} {...props}>
                        {children}
                      </code>
                    </pre>
                  );
                },
                a: ({ href, children, ...props }) => {
                  if (href?.startsWith("#citation-")) {
                    const citId = parseInt(href.replace("#citation-", ""), 10);
                    const citation =
                      m.citations?.find((c) => c.citation_id === citId) || m.citations?.[citId - 1];
                    return (
                      <button
                        type="button"
                        onClick={() => {
                          if (citation) {
                            onHighlightCitation(citation);
                          }
                        }}
                        className="inline-flex items-center gap-1 px-1.5 py-0.2 mx-0.5 rounded text-[10.5px] font-mono-data font-semibold bg-[var(--color-accent-subtle)] text-[var(--color-accent)] border border-[var(--color-accent-border)] hover:bg-[var(--color-accent)] hover:text-white transition-all cursor-pointer align-baseline"
                        title={
                          citation
                            ? `Jump to ${citation.source_file}${citation.section_path ? ` · ${citation.section_path}` : ""} · p.${citation.page}`
                            : `Citation [${citId}]`
                        }
                      >
                        <span>[{citId}]</span>
                        {citation?.chunk_type === "table" && (
                          <span className="text-[9px] px-1 rounded bg-purple-500/20 text-purple-300">
                            Table
                          </span>
                        )}
                        {citation?.extraction_method === "ocr" && (
                          <span className="text-[9px] px-1 rounded bg-amber-500/20 text-amber-300">
                            OCR
                          </span>
                        )}
                      </button>
                    );
                  }
                  return (
                    <a
                      href={href}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-[var(--color-accent)] underline decoration-dotted"
                      {...props}
                    >
                      {children}
                    </a>
                  );
                },
              }}
            >
              {formatContentWithCitations(m.content)}
            </ReactMarkdown>
            {m.content.includes("No LLM is configured") && (
              <div className="pt-2">
                <button
                  type="button"
                  onClick={onOpenKeyModal}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-[var(--color-accent)] text-white text-xs font-semibold hover:bg-[var(--color-accent-hover)] transition-colors shadow-sm"
                >
                  <Key className="w-3.5 h-3.5" />
                  <span>Enter Groq or OpenAI Key (Browser only)</span>
                </button>
              </div>
            )}
          </div>
        ) : m.isStreaming ? (
          <div className="flex items-center gap-1.5 text-xs text-[var(--text-muted)] py-1">
            <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--color-accent)]" />
            <span>Searching documents & generating answer...</span>
          </div>
        ) : null}

        {/* Clickable source citation chips [filename · Section · p.X] */}
        {m.role === "assistant" &&
          !m.isStreaming &&
          !isNotFound &&
          m.citations &&
          m.citations.length > 0 && (
            <div className="mt-2 pt-2 border-t border-[var(--border-subtle)] flex flex-wrap gap-1.5">
              {m.citations.map((cit) => (
                <button
                  key={cit.citation_id}
                  type="button"
                  onClick={() => onHighlightCitation(cit)}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)] hover:border-[var(--color-accent)] text-[10.5px] font-mono-data text-[var(--text-secondary)] hover:text-[var(--color-accent)] transition-colors"
                >
                  <FileText className="w-2.5 h-2.5 shrink-0 text-[var(--color-accent)]" />
                  <span>
                    [{cit.citation_id}] {cit.source_file}
                    {cit.section_path ? ` · ${cit.section_path}` : ""} · p.{cit.page}
                  </span>
                </button>
              ))}
            </div>
          )}

        {/* Assistant Action Bar: Copy, Regenerate, Retry on error */}
        {m.role === "assistant" && !m.isStreaming && m.content && (
          <div className="mt-2 flex items-center gap-2 text-[10.5px] text-[var(--text-muted)]">
            <button
              type="button"
              onClick={() => onCopy(m.id, m.content)}
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded hover:bg-[var(--bg-canvas)] hover:text-[var(--text-primary)] transition-colors"
              title="Copy response"
            >
              {copiedId === m.id ? (
                <>
                  <Check className="w-3 h-3 text-emerald-500" />
                  <span className="text-emerald-500">Copied</span>
                </>
              ) : (
                <>
                  <Copy className="w-3 h-3" />
                  <span>Copy</span>
                </>
              )}
            </button>
            {isLastAssistant && prevUserMsg && (
              <button
                type="button"
                onClick={() => onRegenerate(prevUserMsg)}
                disabled={isQuerying}
                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded hover:bg-[var(--bg-canvas)] hover:text-[var(--text-primary)] transition-colors disabled:opacity-40"
                title={m.error ? "Retry failed question" : "Regenerate answer"}
              >
                <RotateCcw className="w-3 h-3" />
                <span>{m.error ? "Retry" : "Regenerate"}</span>
              </button>
            )}
          </div>
        )}

        {/* Real Citation Check Drawer - only for answers that used retrieval */}
        {m.role === "assistant" &&
          !m.isStreaming &&
          !m.content.startsWith("⚠️") &&
          !m.content.includes("No LLM is configured") &&
          !m.content.includes("Rate Limit Reached") &&
          !isNotFound &&
          Boolean(
            (m.citations && m.citations.length > 0) ||
              (m.citation_check && m.citation_check.total_claims > 0)
          ) && <VerificationDrawer citations={m.citations} citationCheck={m.citation_check} />}

        {/* Contextual Follow-up Suggestions */}
        {isLastAssistant && !m.isStreaming && !m.error && m.followups && m.followups.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {m.followups.map((fq, fIdx) => (
              <button
                key={fIdx}
                type="button"
                onClick={() => onRunQuestion(fq)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-[var(--bg-canvas)] border border-[var(--border-subtle)] hover:border-[var(--color-accent)] text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors text-left"
              >
                <Sparkles className="w-2.5 h-2.5 text-[var(--color-accent)] shrink-0" />
                <span>{fq}</span>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
