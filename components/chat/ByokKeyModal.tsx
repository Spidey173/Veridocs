"use client";

import { useState } from "react";
import { Key, X, Check, Eye, EyeOff, AlertCircle } from "lucide-react";

export interface ByokKeyModalProps {
  value: string;
  hasCustomKey: boolean;
  onChange: (value: string) => void;
  onSave: () => void;
  onClear: () => void;
  onClose: () => void;
}

export function validateByokKey(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return "Please enter an API key, or click Clear Key to remove an existing key.";
  }
  if (/\s/.test(trimmed)) {
    return "API key must not contain spaces or line breaks.";
  }
  if (trimmed.length < 8) {
    return "API key is too short (minimum 8 characters).";
  }
  return null;
}

export default function ByokKeyModal({
  value,
  hasCustomKey,
  onChange,
  onSave,
  onClear,
  onClose,
}: ByokKeyModalProps) {
  const [showKey, setShowKey] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSaveClick = () => {
    const err = validateByokKey(value);
    if (err) {
      setValidationError(err);
      return;
    }
    setValidationError(null);
    onSave();
  };

  return (
    <div
      role="dialog"
      aria-label="Bring Your Own API Key"
      className="p-3 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)] space-y-2 text-xs shadow-md"
    >
      <div className="flex items-center justify-between">
        <span className="font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
          <Key className="w-3.5 h-3.5 text-[var(--color-accent)]" /> Bring Your Own API Key
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close API key modal"
          className="text-[var(--text-muted)] hover:text-[var(--text-primary)]"
        >
          <X className="w-4 h-4" />
        </button>
      </div>
      <p className="text-[11px] text-[var(--text-secondary)] leading-tight">
        Paste an OpenAI or Groq key (
        <code className="bg-[var(--bg-canvas)] px-1 py-0.5 rounded">sk-...</code> /{" "}
        <code className="bg-[var(--bg-canvas)] px-1 py-0.5 rounded">gsk_...</code>). Stored locally
        in your browser only. Never saved to server disk or logs.
      </p>
      <div className="relative flex items-center">
        <input
          type={showKey ? "text" : "password"}
          aria-label="API Key"
          value={value}
          onChange={(e) => {
            if (validationError) setValidationError(null);
            onChange(e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              handleSaveClick();
            } else if (e.key === "Escape") {
              e.preventDefault();
              onClose();
            }
          }}
          placeholder="Paste sk-... or gsk_... key"
          className="w-full p-2 pr-8 text-xs rounded border border-[var(--border-default)] bg-[var(--bg-canvas)] text-[var(--text-primary)] outline-none focus:border-[var(--color-accent)]"
        />
        <button
          type="button"
          onClick={() => setShowKey((prev) => !prev)}
          aria-label={showKey ? "Hide API key" : "Show API key"}
          className="absolute right-2 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
        >
          {showKey ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
        </button>
      </div>
      {validationError && (
        <p role="alert" className="text-[11px] text-[var(--color-error)] flex items-center gap-1">
          <AlertCircle className="w-3 h-3 shrink-0" />
          <span>{validationError}</span>
        </p>
      )}
      <div className="flex items-center justify-end gap-2 pt-1">
        {hasCustomKey && (
          <button
            type="button"
            onClick={() => {
              setValidationError(null);
              onClear();
            }}
            className="px-2.5 py-1 text-[11px] rounded border border-[var(--border-default)] hover:bg-[var(--bg-surface)] text-[var(--color-error)]"
          >
            Clear Key
          </button>
        )}
        <button
          type="button"
          onClick={handleSaveClick}
          className="px-3 py-1 text-[11px] rounded bg-[var(--color-accent)] text-white hover:bg-[var(--color-accent-hover)] font-medium flex items-center gap-1"
        >
          <Check className="w-3 h-3" /> Save
        </button>
      </div>
    </div>
  );
}
