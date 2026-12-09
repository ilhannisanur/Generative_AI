type Props = {
  /** What is loading, read out by screen readers instead of the grey bars. */
  label: string;
  /** How many grey bars stand in for the content. */
  lines: number;
  /** Set where the loading message was a live status before. */
  status?: boolean;
  /** Sets the shape: `skeleton-page`, `skeleton-rows`, `skeleton-panel` or `skeleton-code`. */
  className: string;
};

/** Grey bars in place of content that is still loading. */
export function Skeleton({ label, lines, status = false, className }: Props) {
  return (
    <div className={`skeleton ${className}`} role={status ? "status" : undefined}>
      {/* Not a span, so the bars count from one in the `nth-of-type` rules. */}
      <p className="visually-hidden">{label}</p>
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} className="skeleton-line" aria-hidden="true" />
      ))}
    </div>
  );
}
