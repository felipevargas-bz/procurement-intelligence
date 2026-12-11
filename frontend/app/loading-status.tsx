export function LoadingStatus({ label }: { label: string }) {
  return <p className="loading-status" role="status">
    <span className="loading-spinner" aria-hidden="true" />
    <span>{label}</span>
  </p>;
}
