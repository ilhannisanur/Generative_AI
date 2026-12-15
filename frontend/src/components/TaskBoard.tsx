import { type CSSProperties, memo } from "react";

import type { Task } from "../api/runs";
import { type Agent, agentName, fixOrigin, ROLES, TASK_STATES } from "../run/wording";

type Props = { tasks: Task[]; engineers: Record<string, Agent>; ended: boolean };

type Column = { title: string; statuses: Task["status"][]; always: boolean };

const LIVE_COLUMNS: Column[] = [
  { title: TASK_STATES.pending.text, statuses: ["pending"], always: true },
  { title: TASK_STATES.in_progress.text, statuses: ["in_progress"], always: true },
  { title: TASK_STATES.done.text, statuses: ["done"], always: true },
  { title: TASK_STATES.failed.text, statuses: ["failed"], always: false },
];

// Once the run is over, nothing is up next or in progress any more.
const ENDED_COLUMNS: Column[] = [
  { title: TASK_STATES.done.text, statuses: ["done"], always: true },
  { title: TASK_STATES.failed.text, statuses: ["failed", "in_progress"], always: false },
  { title: "Not started", statuses: ["pending"], always: false },
];

export const TaskBoard = memo(function TaskBoard({ tasks, engineers, ended }: Props) {
  if (tasks.length === 0) {
    return (
      <p className="run-empty">
        {ended
          ? "The project ended before any tasks were planned."
          : "Tasks appear here once the design is ready."}
      </p>
    );
  }
  return (
    <div className="board">
      {(ended ? ENDED_COLUMNS : LIVE_COLUMNS).map(({ title, statuses, always }) => {
        const inColumn = tasks.filter((task) => statuses.includes(task.status));
        if (inColumn.length === 0 && !always) return null;
        return (
          <section key={title} className="board-column" aria-label={title}>
            <h3>
              {title} <span>{inColumn.length}</span>
            </h3>
            <ul>
              {inColumn.map((task) => (
                <Card key={task.id} task={task} engineer={engineers[task.id]} ended={ended} />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
});

type CardProps = { task: Task; engineer: Agent | undefined; ended: boolean };

function Card({ task, engineer, ended }: CardProps) {
  const origin = fixOrigin(task);
  const working = task.status === "in_progress" && !ended;
  const stopped = task.status === "in_progress" && ended;
  return (
    <li
      className={`task task-${stopped ? "stopped" : task.status}`}
      style={{ "--role": ROLES.engineer.color } as CSSProperties}
    >
      <p className="task-title">{task.title}</p>
      {origin && <p className="task-origin">{origin}</p>}
      {engineer && (
        <p className={working ? "task-engineer task-working" : "task-engineer"}>
          {working ? `${agentName(engineer)} is working on it` : agentName(engineer)}
        </p>
      )}
      {stopped && <p className="task-note">Stopped before it was finished</p>}
    </li>
  );
}
