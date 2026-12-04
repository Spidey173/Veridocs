"use client";

import { useRef, useEffect, useState, useCallback, useMemo } from "react";
import {
  Bot,
  CornerDownLeft,
  Sparkles,
  Key,
  Square,
  Trash2,
} from "lucide-react";
import { useAppStore } from "@/lib/store";
import {
  streamQuery,
  getUserApiKey,
  setUserApiKey,
  type CitationInfo,
  type CitationCheckResult,
} from "@/lib/api";
import ByokKeyModal from "./ByokKeyModal";
import MessageBubble from "./MessageBubble";

export default function ChatPanel() {
  const [input, setInput] = useState("");
  const [showKeyModal, setShowKeyModal] = useState(false);
  const [customKeyInput, setCustomKeyInput] = useState("");
  const [hasCustomKey, setHasCustomKey] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [chatScope, setChatScope] = useState<"selected" | "all">("selected");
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

  const targetDocName = activeDocumentName || files[0]?.name || null;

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
        const activeFiles =
          chatScope === "selected" && targetDocName ? [targetDocName] : undefined;

        for await (const event of streamQuery(sessionId, cleanQ, history, activeFiles, controller.signal)) {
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
    [sessionId, isQuerying, messages, chatScope, targetDocName, addMessage, appendToMessage, updateMessage, setQuerying, setCurrentStreamingId]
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
            const isLastAssistant = m.role === "assistant" && idx === messages.length - 1;
            const prevUserMsg =
              idx > 0 && messages[idx - 1]?.role === "user" ? messages[idx - 1].content : null;
            return (
              <MessageBubble
                key={m.id}
                message={m}
                isLastAssistant={isLastAssistant}
                prevUserMsg={prevUserMsg}
                isQuerying={isQuerying}
                copiedId={copiedId}
                onCopy={handleCopy}
                onHighlightCitation={highlightCitation}
                onOpenKeyModal={() => setShowKeyModal(true)}
                onRunQuestion={(q) => runQuestion(q)}
                onRegenerate={(q) => runQuestion(q, messages.slice(0, idx - 1))}
              />
            );
          })
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Input Box Area */}
      <div className="p-3 border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] space-y-2">
        {/* Active Document Scope Indicator & Toggle */}
        {sessionId && targetDocName && (
          <div className="flex items-center justify-between gap-2 px-0.5 text-[11px] text-[var(--text-muted)]">
            <span className="flex items-center gap-1.5 min-w-0 truncate" title={chatScope === "selected" ? `Chatting with ${targetDocName}` : `Chatting across all ${files.length} documents`}>
              <span className="w-1.5 h-1.5 rounded-full bg-[var(--color-accent)] shrink-0" />
              <span className="truncate">
                {chatScope === "selected" ? (
                  <>
                    Using: <strong className="font-medium text-[var(--text-primary)]">{targetDocName}</strong>
                  </>
                ) : (
                  <>
                    Using: <strong className="font-medium text-[var(--text-primary)]">All documents ({files.length})</strong>
                  </>
                )}
              </span>
            </span>
            {files.length > 1 && (
              <button
                type="button"
                onClick={() => setChatScope((prev) => (prev === "selected" ? "all" : "selected"))}
                className="shrink-0 px-1.5 py-0.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:border-[var(--color-accent)] text-[10px] font-mono-data text-[var(--text-secondary)] hover:text-[var(--color-accent)] transition-colors"
                title={chatScope === "selected" ? "Switch to searching all uploaded documents" : `Focus only on ${targetDocName}`}
              >
                {chatScope === "selected" ? `All (${files.length})` : "Selected only"}
              </button>
            )}
          </div>
        )}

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
          <ByokKeyModal
            value={customKeyInput}
            hasCustomKey={hasCustomKey}
            onChange={setCustomKeyInput}
            onSave={handleSaveKey}
            onClear={handleClearKey}
            onClose={() => setShowKeyModal(false)}
          />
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
                ? chatScope === "selected" && targetDocName
                  ? `Ask about ${targetDocName}... (Enter to send)`
                  : "Ask a question about the document... (Enter to send)"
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
