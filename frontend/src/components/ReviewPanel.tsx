import { memo } from "react";

import type { Review, ReviewComment } from "../api/runs";
import type { Latest } from "../run/timeline";
import { projectPath, SEVERITIES, VERDICTS } from "../run/wording";

const SEVERITY_ORDER = Object.keys(SEVERITIES);

/** The comments of each file, the most serious first. */
function byFile(comments: ReviewComment[]): [string, ReviewComment[]][] {
  const files = new Map<string, ReviewComment[]>();
  const sorted = [...comments].sort(
    (a, b) =>
      SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity) ||
      (a.line ?? 0) - (b.line ?? 0),
  );
  for (const comment of sorted) {
    const file = projectPath(comment.file);
    files.set(file, [...(files.get(file) ?? []), comment]);
  }
  return [...files];
}

type Props = { latest: Latest<Review> | null; ended: boolean };

export const ReviewPanel = memo(function ReviewPanel({ latest, ended }: Props) {
  if (!latest) {
    return (
      <p className="run-empty">
        {ended
          ? "The project ended before the code was reviewed."
          : "Comments appear here after the code is reviewed."}
      </p>
    );
  }
  const { verdict, comments } = latest.value;
  return (
    <div className="panel">
      {latest.stale && <p className="panel-stale">From before the latest fixes</p>}
      <p className={`verdict note-${VERDICTS[verdict].tone}`}>{VERDICTS[verdict].text}</p>
      {comments.length === 0 && <p className="panel-meta">The reviewer left no comments.</p>}
      {byFile(comments).map(([file, fileComments]) => (
        <section key={file} className="review-file">
          <h3>{file}</h3>
          <ul className="panel-list">
            {fileComments.map((comment, index) => (
              <li key={index}>
                <p className="panel-meta">
                  <strong className={`severity severity-${comment.severity}`}>
                    {SEVERITIES[comment.severity]}
                  </strong>{" "}
                  {comment.line === null ? "Whole file" : `Line ${comment.line}`}
                </p>
                <p className="comment-text">{comment.text}</p>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
});
