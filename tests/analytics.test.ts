import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AnalyticsDashboardBody } from "../components/workspace/AnalyticsDashboard";

describe("AnalyticsDashboardBody", () => {
  it("renders error banner with server message and Retry button", () => {
    const html = renderToStaticMarkup(
      React.createElement(AnalyticsDashboardBody, {
        data: null,
        loading: false,
        error: "HTTP 500: Analytics query failed",
        onRetry: vi.fn(),
      })
    );

    expect(html).toContain("HTTP 500: Analytics query failed");
    expect(html).toContain("Retry");
  });

  it("renders loading skeleton while fetching initial analytics", () => {
    const html = renderToStaticMarkup(
      React.createElement(AnalyticsDashboardBody, {
        data: null,
        loading: true,
        error: null,
        onRetry: vi.fn(),
      })
    );

    expect(html).toContain("Loading analytics skeleton");
  });

  it("renders zeroed metric cards and empty activity notice when database has no data", () => {
    const html = renderToStaticMarkup(
      React.createElement(AnalyticsDashboardBody, {
        data: {
          documents_uploaded: 0,
          documents_analyzed: 0,
          questions_asked: 0,
          flags_found: 0,
          avg_verification_score: 0,
          by_day: [],
        },
        loading: false,
        error: null,
        onRetry: vi.fn(),
      })
    );

    expect(html).toContain("No activity yet. Upload documents or ask questions to populate metrics.");
    expect(html).toContain("0%");
    expect(html).toContain(">0<");
  });
});

