import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link, useParams } from "react-router";

import { fetchRun, type RunDetail } from "../api/runs";
import { AgentLane } from "../components/AgentLane";
import { CostMeter } from "../components/CostMeter";
import { FilesPanel } from "../components/FilesPanel";
import { NoteView } from "../components/NoteView";
import { PhaseStepper } from "../components/PhaseStepper";
import { ReviewPanel } from "../components/ReviewPanel";
import { RunActions } from "../components/RunActions";
import { Skeleton } from "../components/Skeleton";
import { TaskBoard } from "../components/TaskBoard";
import { TestsPanel } from "../components/TestsPanel";
import { UserRequestCard } from "../components/UserRequestCard";
import { usePageTitle } from "../pageTitle";
import { type Latest, type Timeline, upsertTask } from "../run/timeline";
import { useRunEvents } from "../run/useRunEvents";
import {
  ENDINGS,
  headline,
  NOT_STARTED,
  PHASES,
  readableReason,
  WAITING,
} from "../run/wording";

// Longer ideas are cut in the heading; the full text opens below it.
const HEADING_MAX = 140;

export function RunPage() {
  const { id = "" } = useParams();
  const run = useQuery({
    queryKey: ["run", id],
    queryFn: () => fetchRun(id),
    // The server runs on this machine, so being offline must not hold the request back.
    networkMode: "always",
  });
  usePageTitle(run.data ? headline(run.data.idea, HEADING_MAX) : null);

  if (run.data) return <RunView key={id} run={run.data} />;
  if (run.data === null) return <RunMissing />;
  if (run.isPending) {
    return <Skeleton label="Loading your project…" lines={3} status className="skeleton-page" />;
  }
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
        The link may be wrong, or the project is no longer on the server.{" "}
        <Link to="/runs">See your projects</Link> or <Link to="/new">start a new one</Link>.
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
  if (timeline.waiting) return WAITING[timeline.waiting.kind];
  return timeline.phase ? PHASES[timeline.phase] : NOT_STARTED;
}

/** The loaded run with what the events have changed since. */
function useResults(run: RunDetail, timeline: Timeline) {
  const tasks = useMemo(
    () => timeline.tasks.reduce(upsertTask, run.tasks),
    [run.tasks, timeline.tasks],
  );
  const taskTitles = useMemo(
    () => Object.fromEntries(tasks.map((task) => [task.id, task.title])),
    [tasks],
  );
  const testReport = useMemo(
    () => timeline.testReport ?? loaded(run.test_report),
    [run.test_report, timeline.testReport],
  );
  const review = useMemo(
    () => timeline.review ?? loaded(run.review),
    [run.review, timeline.review],
  );
  return { tasks, taskTitles, testReport, review };
}

function loaded<T>(value: T | null): Latest<T> | null {
  return value === null ? null : { value, stale: false };
}

function RunView({ run }: { run: RunDetail }) {
  const { timeline, connection } = useRunEvents(run.id);
  const { tasks, taskTitles, testReport, review } = useResults(run, timeline);
  if (connection === "missing") return <RunMissing />;

  const end = runEnd(run, timeline);
  const cost = Math.max(run.cost_usd, timeline.costUsd);
  const awaitingAcceptance = !end && timeline.waiting?.kind === "final";

  return (
    <div className="run">
      <header className="run-header">
        <Idea run={run} />
        <div className="run-summary">
          <dl className="run-facts">
            <div>
              <dt>Status</dt>
              <dd role="status">{statusText(timeline, end)}</dd>
            </div>
            <CostMeter cost={cost} budget={run.settings.budget_usd} />
          </dl>
          <RunActions
            runId={run.id}
            cancellable={end === null}
            downloadable={timeline.steps.length > 0}
            complete={end !== null || awaitingAcceptance}
            awaitingAcceptance={awaitingAcceptance}
          />
        </div>
      </header>

      <PhaseStepper
        phase={timeline.phase ?? run.phase}
        fixRound={Math.max(0, ...timeline.tasks.map((task) => task.iteration))}
        // The first build counts as one of the rounds.
        maxFixRounds={run.settings.max_iterations - 1}
        end={end?.status ?? null}
      />

      {/* A finished run also needs the connection, until its story has been replayed. */}
      {connection === "reconnecting" && !timeline.end && (
        <p className="run-connection" role="status">
          The connection to the server was lost. Reconnecting… If this stays, check that the
          server is running.
        </p>
      )}

      {end && <Ending end={end} />}

      {!end && timeline.waiting && (
        <UserRequestCard
          key={timeline.waiting.key}
          runId={run.id}
          request={timeline.waiting}
          spec={timeline.spec}
          design={timeline.design}
        />
      )}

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

      <section aria-labelledby="tasks-title">
        <h2 id="tasks-title" className="section-title">
          Tasks
        </h2>
        <TaskBoard tasks={tasks} engineers={timeline.engineers} ended={end !== null} />
      </section>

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
              ? "The project ended before anyone started working."
              : "The team's work appears here as soon as it starts."}
          </p>
        )}
      </section>

      <div className="results">
        <section aria-labelledby="tests-title">
          <h2 id="tests-title" className="section-title">
            Tests
          </h2>
          <TestsPanel latest={testReport} taskTitles={taskTitles} ended={end !== null} />
        </section>
        <section aria-labelledby="review-title">
          <h2 id="review-title" className="section-title">
            Code review
          </h2>
          <ReviewPanel latest={review} ended={end !== null} />
        </section>
      </div>

      <FilesPanel runId={run.id} steps={timeline.steps} ended={end !== null} />
    </div>
  );
}

function Idea({ run }: { run: RunDetail }) {
  const heading = headline(run.idea, HEADING_MAX);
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
      <p>{end.reason === null ? ending.text : readableReason(end.reason)}</p>
      {end.status !== "succeeded" && (
        <p>
          <Link to="/new">Start a new project</Link>
        </p>
      )}
    </section>
  );
}
