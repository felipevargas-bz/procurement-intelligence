import { api } from "./client";
import type { QuotationDetail } from "./quotation-details";
import type { IngestionIssue } from "./ingestion-notice";

export interface ReviewOffer {
  id: string;
  source_id: string;
  source_revision: number;
  label: string;
  label_style?: string | null;
  quote_revision_id: string | null;
  price_currency: string | null;
  needs_manual_entry?: boolean;
  revision: number;
  facts: { field: string; status: string; value: unknown; missing_kind?: string }[];
  additional_details?: QuotationDetail[] | null;
  duplicate_of?: string | null;
  duplicate_target_id?: string | null;
  has_findings: boolean;
  status: "reviewed" | "pending" | "duplicate" | "stale" | "unavailable";
}

export async function reviewQueue(caseId: string, signal?: AbortSignal) {
  const offers: ReviewOffer[] = [];
  let issues: IngestionIssue[] = [];
  let cursor: string | null = null;
  do {
    const page: { items: ReviewOffer[]; next_cursor: string | null; ingestion_issues?: IngestionIssue[] } = await api(
      `/api/cases/${caseId}/quotation-reviews${cursor ? `?cursor=${cursor}` : ""}`, { signal },
    );
    offers.push(...page.items);
    if (!cursor) issues = page.ingestion_issues ?? [];
    cursor = page.next_cursor;
  } while (cursor);
  return { items: offers, issues };
}
