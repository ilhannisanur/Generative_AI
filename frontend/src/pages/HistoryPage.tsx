import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { fetchRuns, type Run } from "../api/runs";
import { Skeleton } from "../components/Skeleton";
import { usePageTitle } from "../pageTitle";
import { ENDINGS, formatCost, formatDuration, headline, outcome } from "../run/wording";

const HEADING_MAX = 90;
// How often the list is read again while a project is still going.
const REFRESH_MS = 5000;

const dates = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

export function HistoryPage() {
  usePageTitle("Your projects");
  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: fetchRuns,
    // The server runs on this machine, so being offline must not hold the request back.
    networkMode: "always",
    refetchInterval: (query) =>
      query.state.data?.some((run) => run.finished_at === null) ? REFRESH_MS : false,
  });
  const retry = (
    <button
      type="button"
      className="button-secondary"
      onClick={() => void runs.refetch()}
      disabled={runs.isFetching}
    >
      {runs.isFetching ? "Trying…" : "Try again"}
    </button>
  );

  return (
    <section className="history">
      <h1>Your projects</h1>
      {runs.data ? (
        <>
          {runs.isError && (
            <div className="history-notice" role="alert">
              <p>
                The server isn't responding, so this list may be out of date. Check that it is
                running.
              </p>
              {retry}
            </div>
          )}
          {runs.data.length > 0 ? <Projects runs={runs.data} /> : <NoProjects />}
        </>
      ) : runs.isError ? (
        <div className="history-notice" role="alert">
          <p>We couldn't load your projects. Check that the server is running, then try again.</p>
          {retry}
        </div>
      ) : (
        <Skeleton label="Loading your projects…" lines={4} status className="skeleton-rows" />
      )}
    </section>
  );
}

function NoProjects() {
  return (
    <div className="history-notice history-empty">
      <p>You haven't started a project yet. Describe a program and the team will build it.</p>
      <Link to="/new" className="button-primary">
        Describe your program
      </Link>
    </div>
  );
}

/** Totals over every project in the list. */
function Summary({ runs }: { runs: Run[] }) {
  const finished = runs.filter((run) => run.status === "succeeded").length;
  const spent = runs.reduce((total, run) => total + run.cost_usd, 0);
  return (
    <dl className="stats">
      <div>
        <dt>Projects</dt>
        <dd>{runs.length}</dd>
      </div>
      <div>
        <dt>{ENDINGS.succeeded.status}</dt>
        <dd>{finished}</dd>
      </div>
      <div>
        <dt>Total spent</dt>
        <dd>{formatCost(spent)}</dd>
      </div>
    </dl>
  );
}

function Projects({ runs }: { runs: Run[] }) {
  return (
    <>
      <Summary runs={runs} />
      <div className="history-scroll">
        <table className="history-table">
          <thead>
            <tr>
              <th scope="col">Project</th>
              <th scope="col">Outcome</th>
              <th scope="col">Duration</th>
              <th scope="col">Cost</th>
              <th scope="col">Started</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <Row key={run.id} run={run} />
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Row({ run }: { run: Run }) {
  const { text, tone } = outcome(run);
  const started = new Date(run.created_at);
  const finished = run.finished_at === null ? null : new Date(run.finished_at);
  const duration = formatDuration((finished?.getTime() ?? Date.now()) - started.getTime());
  return (
    <tr>
      <th scope="row">
        <Link to={`/runs/${run.id}`}>{headline(run.idea, HEADING_MAX)}</Link>
      </th>
      <td>
        <span className={`note-${tone} history-outcome`}>{text}</span>
      </td>
      <td>{finished ? duration : `${duration} so far`}</td>
      <td>{formatCost(run.cost_usd)}</td>
      <td>
        <time dateTime={run.created_at}>{dates.format(started)}</time>
      </td>
    </tr>
  );
}
