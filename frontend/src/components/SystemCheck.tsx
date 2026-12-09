import { useQuery } from "@tanstack/react-query";

import { fetchHealth, type HealthStatus } from "../api/client";

type Check = {
  key: keyof HealthStatus;
  ready: string;
  notReady: string;
};

const CHECKS: Check[] = [
  {
    key: "database",
    ready: "Project storage is ready.",
    notReady: "Project storage isn't available. Check that the server can write to its data folder.",
  },
  {
    key: "sandbox_daemon",
    ready: "Docker is running.",
    notReady: "Docker isn't running. Start Docker Desktop, then check again.",
  },
  {
    key: "sandbox_image",
    ready: "The sandbox for generated code is installed.",
    notReady: "The sandbox isn't installed yet. Run docker compose build, then check again.",
  },
];

export function SystemCheck() {
  const health = useQuery({ queryKey: ["health"], queryFn: fetchHealth, retry: false });

  let summary: string;
  // Colours the summary; the words say the same.
  let look = "";
  if (health.isPending) summary = "Checking your setup…";
  else if (health.isError) {
    summary = "The server isn't responding.";
    look = " system-check-problem";
  } else if (CHECKS.every((check) => health.data[check.key])) {
    summary = "Everything is ready.";
    look = " system-check-ready";
  } else {
    summary = "Some things need your attention before the team can start.";
    look = " system-check-problem";
  }

  return (
    <section
      className={`system-check${look}`}
      aria-labelledby="system-check-title"
      aria-busy={health.isFetching}
    >
      <div className="system-check-header">
        <h2 id="system-check-title">Your setup</h2>
        <button
          type="button"
          className="button-secondary"
          onClick={() => void health.refetch()}
          disabled={health.isFetching}
        >
          {health.isFetching ? "Checking…" : "Check again"}
        </button>
      </div>
      <p className="system-check-summary" role="status">
        {summary}
      </p>
      {health.isError && (
        <p className="system-check-help">Start the backend, then check again.</p>
      )}
      {health.data && (
        <ul className="checks">
          {CHECKS.map((check) => {
            const ok = health.data[check.key];
            return (
              <li key={check.key} className={ok ? "check check-ok" : "check check-problem"}>
                <span className="check-dot" aria-hidden="true" />
                <span className="visually-hidden">{ok ? "Ready: " : "Needs attention: "}</span>
                {ok ? check.ready : check.notReady}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
