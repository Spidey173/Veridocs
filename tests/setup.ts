import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { useAppStore } from "@/lib/store";

// Polyfill localStorage when Node 25+/26's experimental global shadows jsdom's Storage
function ensureWorkingLocalStorage() {
  if (typeof window === "undefined") return;
  let needsPolyfill = false;
  try {
    needsPolyfill = !window.localStorage || typeof window.localStorage.getItem !== "function";
  } catch {
    needsPolyfill = true;
  }
  if (!needsPolyfill) return;

  const store = new Map<string, string>();
  const memoryStorage: Storage = {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null;
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(String(key), String(value));
    },
  };
  Object.defineProperty(window, "localStorage", { value: memoryStorage, configurable: true, writable: true });
  Object.defineProperty(globalThis, "localStorage", { value: memoryStorage, configurable: true, writable: true });
}
ensureWorkingLocalStorage();

if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = vi.fn();
}

if (typeof URL !== "undefined" && !URL.createObjectURL) {
  URL.createObjectURL = vi.fn(() => "blob:mock-url");
  URL.revokeObjectURL = vi.fn();
}

if (typeof window !== "undefined" && !window.matchMedia) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

afterEach(() => {
  if (typeof document !== "undefined") {
    cleanup();
  }
  useAppStore.setState({
    sessionId: null,
    files: [],
    isUploading: false,
    uploadProgress: 0,
    messages: [],
    suggestedQuestions: [],
    isQuerying: false,
    currentStreamingId: null,
    pendingQuestion: null,
    currentPage: 1,
    totalPages: 1,
    highlightedCitation: null,
    pdfScale: 1.0,
    documentTables: {},
    documentEntities: {},
    documentExtractions: {},
    documentVision: {},
    documentFlags: {},
    documentGraphs: {},
    documentSummaries: {},
    documentReports: {},
    crossDocumentGraph: null,
    activeComparison: null,
    isComparing: false,
    activeSidebarTab: "documents",
    activeDocumentName: null,
    localFileUrls: {},
    leftSidebarCollapsed: false,
    rightSidebarCollapsed: false,
  });
  if (typeof window !== "undefined" && window.localStorage) {
    window.localStorage.clear();
  }
  vi.restoreAllMocks();
});
