import type { AnalyticsResult } from "../../lib/api";

export const EMPTY_ANALYTICS: AnalyticsResult = {
  documents_uploaded: 0,
  documents_analyzed: 0,
  questions_asked: 0,
  flags_found: 0,
  avg_verification_score: 0,
  by_day: [],
};
