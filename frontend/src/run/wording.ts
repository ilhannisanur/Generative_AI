/** The one place that turns run states, events and tools into words for the user. */

import type {
  Review,
  ReviewComment,
  Run,
  RunDetail,
  RunEvent,
  Task,
  TestFailure,
} from "../api/runs";

export type Payload = RunEvent["payload"];
export type Agent = NonNullable<RunEvent["agent"]>;
export type Phase = RunDetail["phase"];
export type EndStatus = Exclude<RunDetail["status"], "running" | "waiting_for_user">;
export type Gate = NonNullable<RunDetail["open_gate"]>;
export type Waiting = Gate | "answers";

export type Tone = "neutral" | "good" | "bad";
export type Note = { text: string; tone: Tone; details: string[] };

export const ROLES: Record<Agent["role"], { name: string; color: string }> = {
  pm: { name: "Product manager", color: "var(--role-pm)" },
  architect: { name: "Architect", color: "var(--role-architect)" },
  engineer: { name: "Engineer", color: "var(--role-engineer)" },
  qa: { name: "Tester", color: "var(--role-qa)" },
  reviewer: { name: "Reviewer", color: "var(--role-reviewer)" },
};

/** Engineers are always numbered because several can work at once. */
export function agentName({ role, instance }: Agent): string {
  const { name } = ROLES[role];
  return role === "engineer" || instance > 1 ? `${name} ${instance}` : name;
}

/** A saved step's author and name, from its commit message. The server starts the message with
 * a task ID (an Engineer's task) or with the author's role, and often names no agent, so the
 * start says who did it and is left out of the title. */
export function describeStep(
  message: string,
  agent: Agent | null,
  taskTitles: Record<string, string>,
): { author: string; title: string; summary: string } {
  const [first = "", ...rest] = message.split("\n");
  const authors: [string, Agent["role"]][] = [
    ["Engineer", "engineer"],
    ["QA", "qa"],
    ...Object.keys(taskTitles).map((id): [string, Agent["role"]] => [id, "engineer"]),
  ];
  const [prefix, role] = authors.find(([word]) => first.startsWith(`${word}: `)) ?? [];
  const title = prefix === undefined ? first : first.slice(prefix.length + 2);
  const author = agent ? agentName(agent) : role ? ROLES[role].name : "The team";
  return {
    author,
    title: title.charAt(0).toUpperCase() + title.slice(1),
    summary: rest.join("\n").trim(),
  };
}

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export function formatCost(amount: number): string {
  return dollars.format(amount);
}

/** The first line of the user's idea, cut to at most `max` characters. */
export function headline(idea: string, max: number): string {
  const [first = ""] = idea.split("\n", 1);
  return first.length > max ? `${first.slice(0, max).trimEnd()}…` : first;
}

/** How long something took, in the two largest units that matter. */
export function formatDuration(milliseconds: number): string {
  const minutes = Math.floor(milliseconds / 60_000);
  if (minutes < 1) return "Under a minute";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ${minutes % 60} min`;
  return `${plural(Math.floor(hours / 24), "day")} ${hours % 24} h`;
}

export const NOT_STARTED = "Getting ready";

export const PHASES: Record<Phase, string> = {
  spec: "Planning",
  design: "Designing",
  build: "Writing code",
  test: "Running tests",
  review: "Reviewing the code",
  done: "Finishing up",
};

/** The phases as steps of the whole project, in order. */
export const STEPS: [Phase, string][] = [
  ["spec", "Planning"],
  ["design", "Designing"],
  ["build", "Writing code"],
  ["test", "Testing"],
  ["review", "Reviewing"],
  ["done", "Done"],
];

export const WAITING: Record<Waiting, string> = {
  spec: "Waiting for your approval of the plan",
  design: "Waiting for your approval of the design",
  final: "Waiting for you to accept the result",
  answers: "Waiting for your answers",
};

/** Where a run stands, in a few words, for the list of projects. */
export function outcome({ status, phase, open_gate }: Run): { text: string; tone: Tone } {
  if (status === "running") return { text: PHASES[phase], tone: "neutral" };
  // A run that waits without an open gate waits for answers to the questions.
  if (status === "waiting_for_user") {
    return { text: WAITING[open_gate ?? "answers"], tone: "neutral" };
  }
  const { status: text, tone } = ENDINGS[status];
  return { text, tone };
}

/** The card that asks the user to act. */
export const REQUESTS: Record<Waiting, { title: string; text: string; action: string }> = {
  answers: {
    title: "The product manager has questions for you.",
    text: "Your answers shape the plan. The team waits until you reply.",
    action: "Answer the questions",
  },
  spec: {
    title: "The plan is ready for you.",
    text: "Read it, change what you like and approve it. Then the design starts.",
    action: "Read the plan",
  },
  design: {
    title: "The design is ready for you.",
    text: "Read it, change what you like and approve it. Then the coding starts.",
    action: "Read the design",
  },
  final: {
    title: "Your project is ready.",
    text: "The tests pass and the code is approved. Look through the results and files below, then accept the result.",
    action: "Accept the result",
  },
};

type Ending = { status: string; title: string; text: string; tone: Tone };
export const ENDINGS: Record<EndStatus, Ending> = {
  succeeded: {
    status: "Finished",
    title: "Your project is finished.",
    text: "Download it above, or read the files at the bottom of this page.",
    tone: "good",
  },
  failed: {
    status: "Stopped",
    title: "The team couldn't finish your project.",
    text: "The server didn't say why.",
    tone: "bad",
  },
  cancelled: {
    status: "Cancelled",
    title: "This project was cancelled.",
    text: "The team stopped working on it.",
    tone: "neutral",
  },
};

const APPROVED: Record<Gate, { plain: string; edited: string }> = {
  spec: { plain: "You approved the plan", edited: "You changed and approved the plan" },
  design: { plain: "You approved the design", edited: "You changed and approved the design" },
  final: { plain: "You accepted the result", edited: "You accepted the result" },
};

export const TASK_STATES: Record<Task["status"], { text: string; tone: Tone }> = {
  pending: { text: "Up next", tone: "neutral" },
  in_progress: { text: "In progress", tone: "neutral" },
  done: { text: "Done", tone: "good" },
  failed: { text: "Not completed", tone: "bad" },
};

/** Listed from the most to the least serious. */
export const SEVERITIES: Record<ReviewComment["severity"], string> = {
  blocker: "Must fix",
  major: "Important",
  minor: "Minor",
};

export const VERDICTS: Record<Review["verdict"], Omit<Note, "details">> = {
  approve: { text: "The code is approved", tone: "good" },
  request_changes: { text: "The code needs changes", tone: "bad" },
};

const FIX_SOURCES: Record<Task["source"], string | null> = {
  design: null,
  test_failure: "From failing tests",
  review: "From review",
};

/** Why a fix task exists. Null for the tasks of the design. */
export function fixOrigin({ source, iteration }: Task): string | null {
  const from = FIX_SOURCES[source];
  return from === null ? null : `${from}, fix round ${iteration}`;
}

// The server reports a test command that failed as a whole under this name, and starts the
// message with a line written for the agents.
const WHOLE_RUN = "(test run)";
const WHOLE_RUN_PROBLEMS: [RegExp, string][] = [
  [/timed out/, "The tests took too long and were stopped."],
  [/without writing a test report/, "The tests stopped before they could report any results."],
  [/^No tests ran/, "No tests were found to run."],
  [/although no test failed/, "The tests reported a problem although none of them failed."],
];

/** A failing test's name and what it printed. `isTest` is false when the whole run failed. */
export function describeFailure({ test, message }: TestFailure): {
  isTest: boolean;
  name: string;
  output: string;
} {
  if (test !== WHOLE_RUN) return { isTest: true, name: test, output: message.trim() };
  const [first = "", ...rest] = message.split("\n");
  const problem = WHOLE_RUN_PROBLEMS.find(([pattern]) => pattern.test(first));
  return {
    isTest: false,
    name: problem ? problem[1] : "The tests couldn't run properly.",
    output: rest.join("\n").trim(),
  };
}

/** The server's reason for a failed run, without its internal name for a test command that
 * failed as a whole. */
export function readableReason(reason: string): string {
  return reason.replaceAll(`the test ${WHOLE_RUN}`, "the test run as a whole");
}

export function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function note(text: string, tone: Tone = "neutral", details: string[] = []): Note {
  return { text, tone, details: details.filter((line) => line.trim() !== "") };
}

/** What an event says in the timeline. Null for events shown another way: streamed text, tool
 * calls, the cost in the header and the final message. */
export function describeEvent(payload: Payload, taskTitles: Record<string, string>): Note | null {
  switch (payload.type) {
    case "agent_text_delta":
    case "tool_call":
    case "tool_result":
    case "usage":
    case "run_finished":
    case "run_failed":
      return null;
    case "phase_changed":
      return note(PHASES[payload.phase]);
    case "agent_started": {
      const title = payload.task_id === null ? undefined : taskTitles[payload.task_id];
      return note(title === undefined ? "Started working" : `Started: ${title}`);
    }
    case "agent_finished":
      return note("Finished working");
    case "spec_submitted":
      return note("The plan is ready", "good", [payload.spec.summary]);
    case "design_submitted": {
      const { stack, tasks, file_tree } = payload.design;
      const size = `${plural(tasks.length, "task")}, ${plural(file_tree.length, "file")}`;
      return note("The design is ready", "good", [stack, size]);
    }
    case "task_result_submitted":
      return note("The work is ready", "good", [payload.result.summary, payload.result.notes]);
    case "test_report_submitted": {
      const { passed, failed, exit_code, failures } = payload.report;
      const details = failures.map((failure) => {
        const { isTest, name, output } = describeFailure(failure);
        return isTest ? `${name}: ${output}` : `${name}\n${output}`.trim();
      });
      if (failed > 0) {
        return note(`${plural(failed, "test")} failed, ${passed} passed`, "bad", details);
      }
      if (exit_code !== 0) return note("The tests couldn't run properly", "bad", details);
      return note(`${plural(passed, "test")} passed`, "good", details);
    }
    case "review_submitted": {
      const { verdict, comments } = payload.review;
      const details = comments.map(({ severity, file, line, text }) => {
        const path = projectPath(file);
        const place = line === null ? path : `${path} line ${line}`;
        return `${SEVERITIES[severity]}, ${place}: ${text}`;
      });
      return note(VERDICTS[verdict].text, VERDICTS[verdict].tone, details);
    }
    case "task_updated": {
      const state = TASK_STATES[payload.task.status];
      return note(`${state.text}: ${payload.task.title}`, state.tone);
    }
    case "commit_created":
      return note("Saved the files from this step");
    case "gate_opened":
      return note(WAITING[payload.gate]);
    case "gate_resolved":
      return note(APPROVED[payload.gate][payload.edited ? "edited" : "plain"], "good");
    case "questions_asked": {
      const questions = payload.questions.map((question) => question.text);
      return note("Questions for you", "neutral", questions);
    }
    case "questions_answered":
      return note("You answered the questions");
  }
}

export type ToolUse = {
  name: string;
  input: Record<string, unknown>;
  /** Null until the result arrives. */
  result: { isError: boolean; output: string } | null;
  /** The agent or the run ended before a result arrived. */
  interrupted: boolean;
};

export type ToolDescription = {
  label: string;
  /** The file, command or search text the tool worked on. */
  target: string;
  state: "running" | "done" | "failed" | "interrupted";
  /** Full text of what happened, such as a command's output. Empty when there is none. */
  body: string;
};

type Labels = { running: string; done: string; failed: string };

/** `target` names the input that says what the tool worked on. */
const WORKSPACE_TOOLS: Record<string, Labels & { target: "path" | "pattern" | "command" }> = {
  list_dir: { running: "Looking in", done: "Looked in", failed: "Couldn't look in", target: "path" },
  read_file: { running: "Reading", done: "Read", failed: "Couldn't read", target: "path" },
  write_file: { running: "Writing", done: "Wrote", failed: "Couldn't write", target: "path" },
  edit_file: { running: "Editing", done: "Edited", failed: "Couldn't edit", target: "path" },
  search: {
    running: "Searching for",
    done: "Searched for",
    failed: "Couldn't search for",
    target: "pattern",
  },
  run_command: { running: "Running", done: "Ran", failed: "Command failed:", target: "command" },
};

function handIn(thing: string): Labels {
  return {
    running: `Handing in ${thing}`,
    done: `Handed in ${thing}`,
    failed: `Handed in ${thing}, but it needs corrections`,
  };
}

// Their inputs and results are addressed to the agents. Other events show the outcome.
const TEAM_TOOLS: Record<string, Labels> = {
  ask_user: {
    running: "Asking you",
    done: "Got your answers",
    failed: "Couldn't ask you, trying again",
  },
  submit_spec: handIn("the plan"),
  submit_design: handIn("the design"),
  submit_task_result: handIn("the work"),
  submit_test_report: handIn("the test results"),
  submit_review: handIn("the review"),
};

const UNKNOWN_TOOL: Labels = {
  running: "Working",
  done: "Completed a step",
  failed: "Tried something that isn't available",
};

const TARGET_MAX = 160;

/** Agents can send malformed input, so a field may be missing or not be text. */
function inputText(tool: ToolUse, field: string): string {
  const value = tool.input[field];
  return typeof value === "string" ? value : "";
}

/** The path as the user knows it: relative to the project, not to the sandbox. */
export function projectPath(path: string): string {
  if (path === "") return "";
  const relative = path.replace(/^\/workspace(\/|$)/, "").replace(/^\.\//, "");
  return relative === "" || relative === "." ? "the project folder" : relative;
}

/** Whether a command failed, and what it printed. The exit code decides the first and is not
 * shown. Null when the command never ran. */
function commandResult(output: string): { failed: boolean; printed: string } | null {
  const match = /^(.*)\n--- stdout ---\n([\s\S]*)\n--- stderr ---\n([\s\S]*)$/.exec(output);
  if (!match) return null;
  const [, status = "", stdout = "", stderr = ""] = match;
  const printed = [stdout.trimEnd(), stderr.trimEnd()].filter((text) => text !== "(empty)");
  const timeout = /^Timed out after (\d+) s/.exec(status);
  if (timeout) printed.unshift(`Stopped after ${timeout[1]} seconds because it didn't finish.`);
  return { failed: status !== "Exit code: 0", printed: printed.join("\n") };
}

// Tool errors are written for the agents. These replace the tool and parameter names in them
// and drop advice on which tool to use instead.
const ERROR_WORDING: [RegExp, string][] = [
  [/^Invalid input[\s\S]*/, "The request was incomplete."],
  [/^There is no tool named[\s\S]*/, "This agent isn't allowed to do that."],
  [/^end_line must not be smaller than start_line\./, "The last line comes before the first one."],
  [/ (Inspect|Change) it with run_command [^.]*\./, ""],
  [/too large for edit_file/, "too large to edit"],
  [/so edit_file cannot change it/, "so it can't be edited"],
  [/^old_text/, "The text to replace"],
  [/ and new_text are identical/, " and the new text are identical"],
];

function errorText(output: string): string {
  return ERROR_WORDING.reduce((text, [pattern, words]) => text.replace(pattern, words), output);
}

function toolBody(tool: ToolUse, output: string): string {
  switch (tool.name) {
    case "list_dir":
      // The first line repeats the folder and how deep the agent looked.
      return output.slice(output.indexOf("\n") + 1);
    case "read_file":
      return output.replace(/ Read a smaller range with start_line and end_line\.\]$/, "]");
    case "write_file":
      return inputText(tool, "content");
    case "edit_file":
      return `Before:\n${inputText(tool, "old_text")}\n\nAfter:\n${inputText(tool, "new_text")}`;
    default:
      return output;
  }
}

export function describeTool(tool: ToolUse): ToolDescription {
  const { name, result } = tool;
  const workspaceTool = WORKSPACE_TOOLS[name];
  let state: ToolDescription["state"] = tool.interrupted ? "interrupted" : "running";
  if (result) state = result.isError ? "failed" : "done";
  let target = "";
  let body = "";

  if (workspaceTool && result) {
    const command = name === "run_command" ? commandResult(result.output) : null;
    if (command) {
      if (command.failed) state = "failed";
      body = command.printed;
    } else {
      body = result.isError ? errorText(result.output) : toolBody(tool, result.output);
    }
  }

  if (workspaceTool) {
    const text = inputText(tool, workspaceTool.target).trim();
    if (workspaceTool.target === "path") target = projectPath(text);
    else {
      const [firstLine = ""] = text.split("\n", 1);
      target = firstLine.slice(0, TARGET_MAX);
      if (target !== text) {
        target += "…";
        body = `${text}\n\n${body}`;
      }
    }
  }

  const labels = workspaceTool ?? TEAM_TOOLS[name] ?? UNKNOWN_TOOL;
  const label = labels[state === "interrupted" ? "running" : state];
  return { label, target, state, body: body.trimEnd() };
}
