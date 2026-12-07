/** Folds a run's events into what the run page shows. */

import type { RunEvent } from "../api/runs";
import {
  type Agent,
  describeEvent,
  describeStep,
  type EndStatus,
  type Note,
  type Phase,
  type ToolUse,
  type Waiting,
} from "./wording";

/** `key` is the `seq` of the event that created the item. */
export type TextItem = { kind: "text"; key: number; text: string };
export type ToolItem = { kind: "tool"; key: number; toolUseId: string } & ToolUse;
export type NoteItem = { kind: "note"; key: number; note: Note };
export type LaneItem = TextItem | ToolItem | NoteItem;

export type Lane = {
  id: string;
  agent: Agent;
  working: boolean;
  /** The last item is text that the next text event continues. */
  textOpen: boolean;
  items: LaneItem[];
};

/** One saved set of changes, which the files panel can show. */
export type Step = { key: number; commit: string; author: string; title: string; summary: string };

export type Timeline = {
  lastSeq: number;
  phase: Phase | null;
  waiting: Waiting | null;
  costUsd: number;
  end: { status: EndStatus; reason: string | null } | null;
  taskTitles: Record<string, string>;
  lanes: Lane[];
  /** Events of the project as a whole, not of one agent. */
  log: NoteItem[];
  steps: Step[];
};

export const EMPTY_TIMELINE: Timeline = {
  lastSeq: 0,
  phase: null,
  waiting: null,
  costUsd: 0,
  end: null,
  taskTitles: {},
  lanes: [],
  log: [],
  steps: [],
};

const ROLE_ORDER: Agent["role"][] = ["pm", "architect", "engineer", "qa", "reviewer"];

function compareLanes({ agent: a }: Lane, { agent: b }: Lane): number {
  return ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role) || a.instance - b.instance;
}

/** Applies events in order and ignores those that were already applied. Lanes and items an
 * event does not touch keep their identity, so React does not render them again. */
export function applyEvents(timeline: Timeline, events: RunEvent[]): Timeline {
  return events.reduce(applyEvent, timeline);
}

function applyEvent(timeline: Timeline, event: RunEvent): Timeline {
  if (event.seq <= timeline.lastSeq) return timeline;
  const next = { ...timeline, ...runChanges(timeline, event.payload), lastSeq: event.seq };
  const note = describeEvent(event.payload, next.taskTitles);
  if (event.agent) next.lanes = applyToLanes(next.lanes, event.agent, event, note);
  else if (note) next.log = [...next.log, { kind: "note", key: event.seq, note }];
  if (event.payload.type === "commit_created") {
    const { commit, message } = event.payload;
    const step = describeStep(message, event.agent ?? null, next.taskTitles);
    next.steps = [...next.steps, { key: event.seq, commit, ...step }];
  }
  if (next.end) next.lanes = next.lanes.map(stopLane);
  return next;
}

function runChanges({ taskTitles }: Timeline, payload: RunEvent["payload"]): Partial<Timeline> {
  switch (payload.type) {
    case "phase_changed":
      return { phase: payload.phase };
    case "gate_opened":
      return { waiting: payload.gate };
    case "questions_asked":
      return { waiting: "answers" };
    case "gate_resolved":
    case "questions_answered":
      return { waiting: null };
    case "usage":
      return { costUsd: payload.run_cost_usd };
    case "design_submitted": {
      const titles = payload.design.tasks.map((task) => [task.id, task.title]);
      return { taskTitles: { ...taskTitles, ...Object.fromEntries(titles) } };
    }
    case "task_updated":
      return { taskTitles: { ...taskTitles, [payload.task.id]: payload.task.title } };
    case "run_finished":
      return { end: { status: payload.status, reason: null } };
    case "run_failed":
      return { end: { status: "failed", reason: payload.reason } };
    default:
      return {};
  }
}

function applyToLanes(lanes: Lane[], agent: Agent, event: RunEvent, note: Note | null): Lane[] {
  const id = `${agent.role}-${agent.instance}`;
  const existing = lanes.find((lane) => lane.id === id);
  if (existing) {
    return lanes.map((lane) => (lane === existing ? applyToLane(lane, event, note) : lane));
  }
  const lane: Lane = { id, agent, working: false, textOpen: false, items: [] };
  return [...lanes, applyToLane(lane, event, note)].sort(compareLanes);
}

function applyToLane(lane: Lane, { seq, payload }: RunEvent, note: Note | null): Lane {
  switch (payload.type) {
    case "agent_text_delta": {
      const last = lane.items.at(-1);
      if (lane.textOpen && last?.kind === "text") {
        const longer: TextItem = { ...last, text: last.text + payload.text };
        return { ...lane, items: [...lane.items.slice(0, -1), longer] };
      }
      const text: TextItem = { kind: "text", key: seq, text: payload.text };
      return { ...lane, textOpen: true, items: [...lane.items, text] };
    }
    case "usage":
      // Marks the end of one reply; text after it belongs to the next one.
      return { ...lane, textOpen: false };
    case "tool_call": {
      const tool: ToolItem = {
        kind: "tool",
        key: seq,
        toolUseId: payload.tool_use_id,
        name: payload.name,
        input: payload.input,
        result: null,
        interrupted: false,
      };
      return { ...lane, textOpen: false, items: [...lane.items, tool] };
    }
    case "tool_result":
      return settleTools(
        lane,
        { result: { isError: payload.is_error, output: payload.output } },
        payload.tool_use_id,
      );
    case "agent_started":
      lane = { ...lane, working: true };
      break;
    case "agent_finished":
      lane = stopLane(lane);
      break;
    case "spec_submitted":
    case "design_submitted":
    case "task_result_submitted":
    case "test_report_submitted":
    case "review_submitted":
      // An accepted hand-in gets no tool result of its own; this event stands in for it.
      lane = settleTools(lane, { result: { isError: false, output: "" } });
      break;
  }
  if (!note) return lane;
  return { ...lane, textOpen: false, items: [...lane.items, { kind: "note", key: seq, note }] };
}

/** Changes the tool calls that have no result yet: one of them, or all without an ID. */
function settleTools(lane: Lane, change: Partial<ToolUse>, toolUseId?: string): Lane {
  const items = lane.items.map((item) => {
    if (item.kind !== "tool" || item.result) return item;
    if (toolUseId !== undefined && item.toolUseId !== toolUseId) return item;
    return { ...item, ...change };
  });
  return { ...lane, items };
}

function stopLane(lane: Lane): Lane {
  return settleTools({ ...lane, working: false }, { interrupted: true });
}
