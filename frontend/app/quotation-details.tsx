import { useLocale } from "./i18n";
import type { ReviewEvidence } from "./proposal-review";

export interface QuotationDetail {
  label: string;
  value: string;
  evidence: ReviewEvidence;
}

export function QuotationDetails({ details, onEvidence }: {
  details?: QuotationDetail[] | null;
  onEvidence?: (evidence: ReviewEvidence) => void;
}) {
  const { t } = useLocale();
  if (!details?.length) return null;
  return <section className="quotation-details" aria-label={t("Additional details suggested by AI")}>
    <h4>{t("Additional details suggested by AI")}</h4>
    <dl>{details.map((detail) => <div key={JSON.stringify([detail.label, detail.value, detail.evidence.id])}>
      <dt>{detail.label}</dt>
      <dd>{detail.value}
        {onEvidence ? <button type="button" className="quiet-button review-evidence-link"
          aria-label={t("View {field} in the original", { field: detail.label })}
          onClick={() => onEvidence(detail.evidence)}>{t("View in the original")}</button>
          : <small><q>{detail.evidence.excerpt}</q></small>}
      </dd>
    </div>)}</dl>
  </section>;
}
