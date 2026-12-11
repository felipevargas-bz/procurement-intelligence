import { useLocale } from "./i18n";

export interface IngestionIssue {
  source_id: string;
  source_label: string;
  source_revision: number;
  code: "PROCESSING" | "EXTRACTION_FAILED" | "PARTIAL_EXTRACTION";
  unresolved_copies: { label: string; target: string }[];
  unresolved_offers: string[];
}

export function IngestionNotice({ issues, onOpen }: {
  issues?: IngestionIssue[];
  onOpen?: (issue: IngestionIssue) => void;
}) {
  const { t } = useLocale();
  if (!issues?.length) return null;
  return <section className="setup-feedback" aria-label={t("Extraction is incomplete")}>
    <strong>{t("Extraction is incomplete")}</strong>
    <p>{t("Review source processing before relying on this comparison.")}</p>
    {issues.map((issue) => <div key={issue.source_id}>
      {issue.unresolved_copies.length > 0 || issue.unresolved_offers.length > 0 ? <ul>
        {issue.unresolved_copies.map((copy, index) => <li key={index}>{t("Could not link {label} to {target}.", copy)}</li>)}
        {issue.unresolved_offers.map((label, index) => <li key={index}>{t("Could not verify quotation {label} from the source.", { label })}</li>)}
      </ul> : <p>{t(issue.code === "PROCESSING" ? "A source is still being processed."
        : issue.code === "EXTRACTION_FAILED" ? "A source could not be processed." : "Some source details could not be extracted.")}</p>}
    </div>)}
    {onOpen && <button type="button" className="quiet-button" onClick={() => onOpen(issues[0])}>
      {t("Review source processing")}
    </button>}
  </section>;
}
