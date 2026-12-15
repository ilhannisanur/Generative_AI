import { memo } from "react";

import type { TestReport } from "../api/runs";
import type { Latest } from "../run/timeline";
import { describeFailure, plural } from "../run/wording";

type Props = {
  latest: Latest<TestReport> | null;
  taskTitles: Record<string, string>;
  ended: boolean;
};

export const TestsPanel = memo(function TestsPanel({ latest, taskTitles, ended }: Props) {
  if (!latest) {
    return (
      <p className="run-empty">
        {ended
          ? "The project ended before the tests ran."
          : "Results appear here after the first test run."}
      </p>
    );
  }
  const { passed, failed, failures } = latest.value;
  // The server describes only the first of very many failures.
  const unlisted = failed - failures.length;
  return (
    <div className="panel">
      {latest.stale && <p className="panel-stale">From before the latest fixes</p>}
      <p className="counts">
        <span className="count-passed">{passed} passed</span>
        <span className={failed > 0 ? "count-failed" : undefined}>{failed} failed</span>
      </p>
      {failures.length > 0 && (
        <ul className="panel-list">
          {failures.map((failure, index) => {
            const { isTest, name, output } = describeFailure(failure);
            const related = failure.related_task_ids.flatMap((id) => taskTitles[id] ?? []);
            return (
              <li key={index}>
                <p className={isTest ? "failure-test" : "failure-run"}>{name}</p>
                {related.length > 0 && (
                  <p className="panel-meta">Related: {related.join("; ")}</p>
                )}
                {output !== "" && (
                  <details>
                    <summary>What went wrong</summary>
                    <pre className="output output-long" tabIndex={0}>
                      {output}
                    </pre>
                  </details>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {unlisted > 0 && (
        <p className="panel-meta">{plural(unlisted, "more failure")} not listed here.</p>
      )}
    </div>
  );
});
