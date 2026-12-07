import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { fetchRun, type RunDetail } from "../api/runs";
import { AgentLane } from "../components/AgentLane";
import { FilesPanel } from "../components/FilesPanel";
import { NoteView } from "../components/NoteView";
import type { Timeline } from "../run/timeline";
import { useRunEvents } from "../run/useRunEvents";
import { ENDINGS, NOT_STARTED, PHASES, WAITING } from "../run/wording";

// Longer ideas are cut in the heading; the full text opens below it.
const HEADING_MAX = 140;

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export function RunPage() {
  const { id = "" } = useParams();
  const run = useQuery({
    queryKey: ["run", id],
    queryFn: () => fetchRun(id),
    // The server runs on this machine, so being offline must not hold the request back.
    networkMode: "always",
  });

  if (run.data) return <RunView key={id} run={run.data} />;
  if (run.data === null) return <RunMissing />;
  if (run.isPending) return <p role="status">Loading your project…</p>;
  return (
    <section className="intro">
      <h1>We couldn't load this project.</h1>
      <p className="lede">Check that the server is running, then try again.</p>
      <button
        type="button"
        className="button-primary"
        onClick={() => void run.refetch()}
        disabled={run.isFetching}
      >
        {run.isFetching ? "Trying…" : "Try again"}
      </button>
    </section>
  );
}

function RunMissing() {
  return (
    <section className="intro">
      <h1>We couldn't find this project.</h1>
      <p className="lede">
        <Link to="/new">Start a new project</Link>
      </p>
    </section>
  );
}

/** How the run ended, or null while it is going. While the events of a finished run are still
 * loading, the run itself already says so. */
function runEnd(run: RunDetail, timeline: Timeline): Timeline["end"] {
  if (timeline.end) return timeline.end;
  if (run.status === "running" || run.status === "waiting_for_user") return null;
  return { status: run.status, reason: run.failure_reason };
}

function statusText(timeline: Timeline, end: Timeline["end"]): string {
  if (end) return ENDINGS[end.status].status;
  if (timeline.waiting) return WAITING[timeline.waiting];
  return timeline.phase ? PHASES[timeline.phase] : NOT_STARTED;
}

function RunView({ run }: { run: RunDetail }) {
  const { timeline, connection } = useRunEvents(run.id);
  if (connection === "missing") return <RunMissing />;

  const end = runEnd(run, timeline);
  const cost = Math.max(run.cost_usd, timeline.costUsd);

  return (
    <div className="run">
      <header className="run-header">
        <Idea run={run} />
        <dl className="run-facts">
          <div>
            <dt>Status</dt>
            <dd role="status">{statusText(timeline, end)}</dd>
          </div>
          <div>
            <dt>Cost so far</dt>
            <dd>
              {dollars.format(cost)} of {dollars.format(run.settings.budget_usd)}
            </dd>
          </div>
        </dl>
      </header>

      {connection === "reconnecting" && !end && (
        <p className="run-connection" role="status">
          The connection to the server was lost. Reconnecting…
        </p>
      )}

      {end && <Ending end={end} />}

      {timeline.log.length > 0 && (
        <section aria-labelledby="progress-title">
          <h2 id="progress-title" className="section-title">
            Progress
          </h2>
          <ol className="run-log">
            {timeline.log.map((item) => (
              <li key={item.key}>
                <NoteView note={item.note} />
              </li>
            ))}
          </ol>
        </section>
      )}

      <section aria-labelledby="team-title">
        <h2 id="team-title" className="section-title">
          The team at work
        </h2>
        {timeline.lanes.length > 0 ? (
          <div className="lanes">
            {timeline.lanes.map((lane) => (
              <AgentLane key={lane.id} lane={lane} />
            ))}
          </div>
        ) : (
          <p className="run-empty">
            {timeline.end
              ? "No one started working on this project."
              : "The team's work appears here as soon as it starts."}
          </p>
        )}
      </section>

      <FilesPanel runId={run.id} steps={timeline.steps} ended={end !== null} />
    </div>
  );
}

function Idea({ run }: { run: RunDetail }) {
  const [firstLine = ""] = run.idea.split("\n", 1);
  const heading =
    firstLine.length > HEADING_MAX ? `${firstLine.slice(0, HEADING_MAX).trimEnd()}…` : firstLine;
  return (
    <div className="run-idea">
      <h1>{heading}</h1>
      {(heading !== run.idea || run.constraints !== "") && (
        <details>
          <summary>What you asked for</summary>
          <p>{run.idea}</p>
          {run.constraints !== "" && <p>Requirements: {run.constraints}</p>}
        </details>
      )}
    </div>
  );
}

function Ending({ end }: { end: NonNullable<Timeline["end"]> }) {
  const ending = ENDINGS[end.status];
  return (
    <section className={`ending ending-${ending.tone}`} role="status">
      <h2>{ending.title}</h2>
      <p>{end.reason ?? ending.text}</p>
    </section>
  );
}
