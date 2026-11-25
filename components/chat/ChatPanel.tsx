"use client";

import { useRef, useEffect, useState, useCallback, useMemo } from "react";
import {
  Loader2,
  Bot,
  User,
  CornerDownLeft,
  Sparkles,
  Key,
  Check,
  X,
  Square,
  Copy,
  RotateCcw,
  Trash2,
  FileText,
} from "lucide-react";
import { useAppStore } from "@/lib/store";
import { streamQuery, getUserApiKey, setUserApiKey, type CitationInfo, type CitationCheckResult } from "@/lib/api";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import VerificationDrawer from "./VerificationDrawer";

function formatContentWithCitations(content: string): string {
  if (!content) return "";
  // Strip raw retrieval markers like 【...】 or convert 【1】 to [1]
  let text = content.replace(/【(\d+)】/g, "[$1]").replace(/【[^】]*】/g, "");
  // Convert [1], [2] to [[1]](#citation-1) for ReactMarkdown anchor component
  text = text.replace(/(?<!\[)\[(\d+)\](?!\()/g, "[[$1]](#citation-$1)");
  return text;
}

export default function ChatPanel() {
  const [input, setInput] = useState("");
  const [showKeyModal, setShowKeyModal] = useState(false);
  const [customKeyInput, setCustomKeyInput] = useState("");
  const [hasCustomKey, setHasCustomKey] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const k = getUserApiKey();
    setHasCustomKey(Boolean(k));
    if (k) setCustomKeyInput(k);
  }, []);

  const handleSaveKey = () => {
    setUserApiKey(customKeyInput);
    setHasCustomKey(Boolean(customKeyInput.trim()));
    setShowKeyModal(false);
  };

  const handleClearKey = () => {
    setUserApiKey("");
    setCustomKeyInput("");
    setHasCustomKey(false);
    setShowKeyModal(false);
  };

  const {
    sessionId,
    files,
    messages,
    suggestedQuestions,
    documentSummaries,
    activeDocumentName,
    isQuerying,
    pendingQuestion,
    addMessage,
    appendToMessage,
    updateMessage,
    clearMessages,
    setQuerying,
    setCurrentStreamingId,
    setPendingQuestion,
    highlightCitation,
  } = useAppStore();

  const starterQuestions = useMemo(() => {
    const activeDoc = files.find((f) => f.name === activeDocumentName) || files[0];
    const summaryDoc = activeDoc?.documentId ? documentSummaries[activeDoc.documentId] : undefined;
    const summaryData = summaryDoc?.status === "ready" ? summaryDoc.summary : null;
    if (summaryData) {
      const derived: string[] = [];
      if (summaryData.main_purpose) {
        derived.push(`Summarize ${activeDoc?.name || "this document"}`);
      }
      if (summaryData.important_points && summaryData.important_points.length > 0) {
        derived.push("What are the most important findings and obligations?");
      }
      if (summaryData.key_information && summaryData.key_information.length > 0) {
        derived.push("What are the key numbers, dates, and terms?");
      }
      if (derived.length > 0) return derived.slice(0, 3);
    }
    if (suggestedQuestions && suggestedQuestions.length > 0) {
      return suggestedQuestions.slice(0, 3);
    }
    if (activeDocumentName?.includes("sample_agreement")) {
      return [
        "What are the payment terms in this agreement?",
        "What is the limitation of liability and uptime SLA?",
        "What data protection and encryption standards are required?",
      ];
    }
    return [
      "Summarize this document",
      "What are the key points?",
      "What are the main requirements and dates?",
    ];
  }, [files, activeDocumentName, documentSummaries, suggestedQuestions]);

  useEffect(() => {
    if (pendingQuestion) {
      setInput(pendingQuestion);
      setPendingQuestion(null);
      inputRef.current?.focus();
    }
  }, [pendingQuestion, setPendingQuestion]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    e.target.style.height = "auto";
    e.target.style.height = Math.min(e.target.scrollHeight, 120) + "px";
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const handleStopStreaming = useCallback(() => {
    abortControllerRef.current?.abort();
  }, []);

  const handleCopy = useCallback((id: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedId(id);
    setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1500);
  }, []);

  const runQuestion = useCallback(
    async (question: string, priorMessages?: typeof messages) => {
      if (!question.trim() || !sessionId || isQuerying) return;
      const cleanQ = question.trim();

      const userMsgId = `user-${Date.now()}`;
      addMessage({
        id: userMsgId,
        role: "user",
        content: cleanQ,
        timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      });

      const aiMsgId = `ai-${Date.now() + 1}`;
      addMessage({
        id: aiMsgId,
        role: "assistant",
        content: "",
        isStreaming: true,
        timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      });

      const controller = new AbortController();
      abortControllerRef.current = controller;
      setQuerying(true);
      setCurrentStreamingId(aiMsgId);

      try {
        const historySource = priorMessages || messages;
        const history = historySource
          .filter((m) => !m.isStreaming && !m.error)
          .slice(-6)
          .map((m) => ({ role: m.role, content: m.content }));

        const citations: CitationInfo[] = [];
        let citationCheck: CitationCheckResult | undefined = undefined;
        let followups: string[] = [];

        for await (const event of streamQuery(sessionId, cleanQ, history, undefined, controller.signal)) {
          switch (event.event) {
            case "token":
              appendToMessage(aiMsgId, (event.data?.text as string) || "");
              break;
            case "citation":
              citations.push(event.data as unknown as CitationInfo);
              break;
            case "citation_check":
              citationCheck = event.data as unknown as CitationCheckResult;
              break;
            case "followups":
              if (Array.isArray(event.data?.suggestions)) {
                followups = event.data.suggestions as string[];
              }
              break;
            case "error":
              appendToMessage(aiMsgId, `\n\n⚠️ Error: ${(event.data?.message as string) || "Unknown error"}`);
              updateMessage(aiMsgId, { error: true });
              break;
            case "done":
              updateMessage(aiMsgId, {
                isStreaming: false,
                citations,
                citation_check: citationCheck,
                followups,
              });
              break;
          }
        }
        updateMessage(aiMsgId, { isStreaming: false, citations, citation_check: citationCheck, followups });
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === "AbortError") {
          updateMessage(aiMsgId, { isStreaming: false });
        } else {
          const rawMsg = err instanceof Error ? err.message : "Failed to query document.";
          let userFriendlyMsg = `Error: ${rawMsg}`;
          if (rawMsg.toLowerCase().includes("rate limit")) {
            userFriendlyMsg = `⚠️ **Rate Limit Reached**: ${rawMsg}`;
          } else if (rawMsg.includes("Failed to fetch") || rawMsg.includes("NetworkError")) {
            userFriendlyMsg =
              "⚠️ **Connection failed**: Could not reach the Veridocs backend. Please check that the API server is running.";
          }
          updateMessage(aiMsgId, {
            content: userFriendlyMsg,
            isStreaming: false,
            error: true,
          });
        }
      } finally {
        abortControllerRef.current = null;
        setQuerying(false);
        setCurrentStreamingId(null);
      }
    },
    [sessionId, isQuerying, messages, addMessage, appendToMessage, updateMessage, setQuerying, setCurrentStreamingId]
  );

  const handleSubmit = useCallback(async () => {
    if (!input.trim() || !sessionId || isQuerying) return;
    const question = input.trim();
    setInput("");
    if (inputRef.current) {
      inputRef.current.style.height = "auto";
    }
    await runQuestion(question);
  }, [input, sessionId, isQuerying, runQuestion]);

  return (
    <div className="h-full flex flex-col bg-[var(--bg-surface)] text-[var(--text-primary)] select-none">
      {/* Compact Chat Toolbar */}
      {messages.length > 0 && (
        <div className="px-4 py-1.5 border-b border-[var(--border-subtle)] flex items-center justify-between text-[11px] text-[var(--text-muted)] bg-[var(--bg-canvas)]">
          <span>{messages.length} messages</span>
          <button
            type="button"
            onClick={clearMessages}
            disabled={isQuerying}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)] transition-colors disabled:opacity-40"
            title="Clear conversation"
          >
            <Trash2 className="w-3 h-3" />
            <span>New chat</span>
          </button>
        </div>
      )}

      {/* Messages Scroll Area */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {messages.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center p-6 text-xs text-[var(--text-muted)] space-y-4">
            <div className="w-10 h-10 rounded-full bg-[var(--color-accent-subtle)] text-[var(--color-accent)] flex items-center justify-center">
              <Bot className="w-5 h-5" />
            </div>
            <div className="max-w-sm space-y-1">
              <p className="font-semibold text-sm text-[var(--text-primary)]">
                Ask Questions Grounded in Document Text
              </p>
              <p className="text-xs text-[var(--text-secondary)] leading-relaxed">
                Veridocs retrieves relevant chunks, streams answers with exact page citations, and verifies claim support.
              </p>
            </div>

            {/* Dynamic Contextual Question Prompts */}
            <div className="w-full max-w-sm space-y-1.5 pt-2 text-left">
              {starterQuestions.map((prompt, idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => runQuestion(prompt)}
                  className="w-full p-2 rounded bg-[var(--bg-subtle)] border border-[var(--border-subtle)] hover:border-[var(--color-accent)] text-xs text-[var(--text-primary)] transition-colors flex items-center gap-2"
                >
                  <Sparkles className="w-3.5 h-3.5 text-[var(--color-accent)] shrink-0" />
                  <span className="truncate">{prompt}</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m, idx) => {
            const isLastAssistant =
              m.role === "assistant" && idx === messages.length - 1;
            const prevUserMsg =
              idx > 0 && messages[idx - 1]?.role === "user"
                ? messages[idx - 1].content
                : null;
            const isNotFound =
              m.content.toLowerCase().includes("not found in the document") ||
              m.content.toLowerCase().includes("couldn't find this in the document");
            return (
            <div
              key={m.id}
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
                          <thead className="bg-[var(--bg-subtle)] border-b border-[var(--border-subtle)] text-[var(--text-secondary)] font-semibold" {...props} />
                        ),
                        th: ({ ...props }) => (
                          <th className="px-2.5 py-1.5 font-semibold text-[var(--text-primary)]" {...props} />
                        ),
                        td: ({ ...props }) => (
                          <td className="px-2.5 py-1.5 border-b border-[var(--border-subtle)] last:border-0" {...props} />
                        ),
                        ul: ({ ...props }) => (
                          <ul className="list-disc pl-4 space-y-1 my-1.5" {...props} />
                        ),
                        ol: ({ ...props }) => (
                          <ol className="list-decimal pl-4 space-y-1 my-1.5" {...props} />
                        ),
                        li: ({ ...props }) => (
                          <li className="leading-relaxed" {...props} />
                        ),
                        strong: ({ ...props }) => (
                          <strong className="font-semibold text-[var(--text-primary)]" {...props} />
                        ),
                        code: ({ className, children, ...props }) => {
                          const isInline = !className && !String(children).includes("\n");
                          return isInline ? (
                            <code className="px-1 py-0.5 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)] font-mono text-[11px] text-[var(--color-accent)]" {...props}>
                              {children}
                            </code>
                          ) : (
                            <pre className="p-2.5 my-2 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)] font-mono text-[11px] overflow-x-auto">
                              <code className={className} {...props}>{children}</code>
                            </pre>
                          );
                        },
                        a: ({ href, children, ...props }) => {
                          if (href?.startsWith("#citation-")) {
                            const citId = parseInt(href.replace("#citation-", ""), 10);
                            const citation = m.citations?.find((c) => c.citation_id === citId) || m.citations?.[citId - 1];
                            return (
                              <button
                                type="button"
                                onClick={() => {
                                  if (citation) {
                                    highlightCitation(citation);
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
                                  <span className="text-[9px] px-1 rounded bg-purple-500/20 text-purple-300">Table</span>
                                )}
                                {citation?.extraction_method === "ocr" && (
                                  <span className="text-[9px] px-1 rounded bg-amber-500/20 text-amber-300">OCR</span>
                                )}
                              </button>
                            );
                          }
                          return (
                            <a href={href} target="_blank" rel="noopener noreferrer" className="text-[var(--color-accent)] underline decoration-dotted" {...props}>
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
                          onClick={() => setShowKeyModal(true)}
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
                          onClick={() => highlightCitation(cit)}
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
                      onClick={() => handleCopy(m.id, m.content)}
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
                        onClick={() => runQuestion(prevUserMsg, messages.slice(0, idx - 1))}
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
                  Boolean((m.citations && m.citations.length > 0) || (m.citation_check && m.citation_check.total_claims > 0)) && (
                    <VerificationDrawer
                      citations={m.citations}
                      citationCheck={m.citation_check}
                    />
                )}

                {/* Contextual Follow-up Suggestions */}
                {isLastAssistant &&
                  !m.isStreaming &&
                  !m.error &&
                  m.followups &&
                  m.followups.length > 0 && (
                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      {m.followups.map((fq, fIdx) => (
                        <button
                          key={fIdx}
                          type="button"
                          onClick={() => runQuestion(fq)}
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
          })
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Input Box Area */}
      <div className="p-3 border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] space-y-2">
        {/* Key Status & Rate Limit Indicator */}
        <div className="flex items-center justify-between px-0.5 text-[11px] text-[var(--text-muted)]">
          <span className="flex items-center gap-1.5">
            <span className={`w-1.5 h-1.5 rounded-full ${hasCustomKey ? "bg-emerald-500" : "bg-amber-500"}`} />
            {hasCustomKey ? "Custom API key active (unlimited)" : "Public demo (20 queries/hr per IP)"}
          </span>
          <button
            type="button"
            onClick={() => setShowKeyModal(true)}
            className="hover:text-[var(--color-accent)] underline decoration-dotted transition-colors flex items-center gap-1"
          >
            <Key className="w-3 h-3" />
            {hasCustomKey ? "Edit Key" : "Add Key (Bypass limits)"}
          </button>
        </div>

        {/* Custom Key Modal */}
        {showKeyModal && (
          <div className="p-3 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] space-y-2 text-xs shadow-md">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
                <Key className="w-3.5 h-3.5 text-[var(--color-accent)]" /> Bring Your Own API Key
              </span>
              <button
                type="button"
                onClick={() => setShowKeyModal(false)}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-[11px] text-[var(--text-secondary)] leading-tight">
              Paste an OpenAI or Groq key (<code className="bg-[var(--bg-canvas)] px-1 py-0.5 rounded">sk-...</code> / <code className="bg-[var(--bg-canvas)] px-1 py-0.5 rounded">gsk_...</code>). Stored locally in your browser only. Never saved to server disk or logs.
            </p>
            <input
              type="password"
              value={customKeyInput}
              onChange={(e) => setCustomKeyInput(e.target.value)}
              placeholder="Paste sk-... or gsk_... key"
              className="w-full p-2 text-xs rounded border border-[var(--border-default)] bg-[var(--bg-canvas)] text-[var(--text-primary)] outline-none focus:border-[var(--color-accent)]"
            />
            <div className="flex items-center justify-end gap-2 pt-1">
              {hasCustomKey && (
                <button
                  type="button"
                  onClick={handleClearKey}
                  className="px-2.5 py-1 text-[11px] rounded border border-[var(--border-default)] hover:bg-[var(--bg-surface)] text-[var(--color-error)]"
                >
                  Clear Key
                </button>
              )}
              <button
                type="button"
                onClick={handleSaveKey}
                className="px-3 py-1 text-[11px] rounded bg-[var(--color-accent)] text-white hover:bg-[var(--color-accent-hover)] font-medium flex items-center gap-1"
              >
                <Check className="w-3 h-3" /> Save
              </button>
            </div>
          </div>
        )}

        <div className="relative border border-[var(--border-default)] rounded-lg focus-within:border-[var(--color-accent)] bg-[var(--bg-canvas)] transition-colors">
          <textarea
            ref={inputRef}
            rows={1}
            value={input}
            onChange={handleInputChange}
            onKeyDown={handleKeyDown}
            disabled={!sessionId || isQuerying}
            placeholder={
              sessionId
                ? "Ask a question about the document... (Enter to send)"
                : "Upload a document to start asking questions..."
            }
            className="w-full p-2.5 pr-10 text-xs bg-transparent text-[var(--text-primary)] placeholder:text-[var(--text-muted)] resize-none outline-none max-h-32 disabled:opacity-50"
          />

          {isQuerying ? (
            <button
              type="button"
              onClick={handleStopStreaming}
              className="absolute right-2 bottom-2 p-1.5 rounded bg-rose-500/90 text-white hover:bg-rose-500 transition-colors"
              title="Stop generating"
            >
              <Square className="w-3.5 h-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              disabled={!input.trim() || !sessionId}
              onClick={handleSubmit}
              className="absolute right-2 bottom-2 p-1.5 rounded bg-[var(--color-accent)] text-white hover:bg-[var(--color-accent-hover)] transition-colors disabled:opacity-30 disabled:hover:bg-[var(--color-accent)]"
              title="Send question"
            >
              <CornerDownLeft className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
