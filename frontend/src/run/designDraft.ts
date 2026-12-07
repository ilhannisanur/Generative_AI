/** The design as the user edits it, and the rules an edited design must meet. */

import type { Design, TaskPlan } from "../api/runs";
import { type Errors, newKey, type Row } from "../components/Field";

export type InterfaceDraft = {
  key: string;
  /** The key of its file. Null when none is chosen or the design named something else. */
  file: string | null;
  /** What the design named, when that isn't a planned file. */
  module: string;
  description: string;
  /** One per line. */
  signatures: string;
};

export type TaskDraft = {
  /** The task's ID on the server. */
  key: string;
  title: string;
  description: string;
  /** Keys of the files it may create or change. */
  files: string[];
  /** Keys of the tasks it waits for. */
  after: string[];
};

export type DesignDraft = {
  stack: string;
  testCommand: string;
  files: Row[];
  interfaces: InterfaceDraft[];
  tasks: TaskDraft[];
};

export const TEST_COMMAND_RULE =
  "Use one plain pytest or node --test command, such as python -m pytest -q.";
// Mirrors the server, which runs the test command without a shell.
const SHELL_OPERATORS = ["&&", "||", ";", "|", ">", "<", "`", "$("];

/** The path relative to the project, or null when it doesn't name something inside it. */
function cleanPath(path: string): string | null {
  const relative = path.trim().replaceAll("\\", "/").replace(/^\/workspace\//, "");
  if (relative.startsWith("/") || /^[a-z]:/i.test(relative)) return null;
  const parts: string[] = [];
  for (const part of relative.split("/")) {
    if (part === "" || part === ".") continue;
    if (part !== "..") parts.push(part);
    else if (parts.pop() === undefined) return null;
  }
  return parts.length === 0 ? null : parts.join("/");
}

function tidyPath(path: string): string {
  return cleanPath(path) ?? path.trim();
}

export function toDraft(design: Design): DesignDraft {
  const paths = [...new Set(design.file_tree.map(tidyPath))];
  const files = paths.map((text, index) => ({ key: `file${index + 1}`, text }));
  const fileKey = (path: string) => files.find(({ text }) => text === tidyPath(path))?.key;
  return {
    stack: design.stack,
    testCommand: design.test_command,
    files,
    interfaces: design.interfaces.map(({ module, description, signatures }, index) => {
      const file = fileKey(module) ?? null;
      return {
        key: `interface${index + 1}`,
        file,
        module: file === null ? module : "",
        description,
        signatures: signatures.join("\n"),
      };
    }),
    tasks: design.tasks.map((task) => ({
      key: task.id,
      title: task.title,
      description: task.description,
      files: [...new Set(task.owned_files.flatMap((path) => fileKey(path) ?? []))],
      after: task.depends_on,
    })),
  };
}

function isFilled({ description, signatures }: InterfaceDraft): boolean {
  return description.trim() !== "" || signatures.trim() !== "";
}

/** Files and interfaces left empty are dropped. */
export function toDesign(draft: DesignDraft): Design {
  const files = draft.files.filter(({ text }) => text.trim() !== "");
  const pathsOf = (keys: string[]) =>
    files.filter(({ key }) => keys.includes(key)).map(({ text }) => tidyPath(text));
  return {
    stack: draft.stack.trim(),
    file_tree: files.map(({ text }) => tidyPath(text)),
    interfaces: draft.interfaces.filter(isFilled).map((item) => ({
      module: item.file === null ? item.module : (pathsOf([item.file])[0] ?? ""),
      description: item.description.trim(),
      signatures: item.signatures.split("\n").filter((line) => line.trim() !== ""),
    })),
    test_command: draft.testCommand.trim(),
    tasks: draft.tasks.map((task) => ({
      id: task.key,
      title: task.title.trim(),
      description: task.description.trim(),
      owned_files: pathsOf(task.files),
      depends_on: draft.tasks.map(({ key }) => key).filter((key) => task.after.includes(key)),
    })),
  };
}

/** Changes the file list. A removed file also leaves the tasks and takes its interface along. */
export function withFiles(draft: DesignDraft, files: Row[]): DesignDraft {
  const exists = (key: string) => files.some((file) => file.key === key);
  return {
    ...draft,
    files,
    interfaces: draft.interfaces.filter(({ file }) => file === null || exists(file)),
    tasks: draft.tasks.map((task) => ({ ...task, files: task.files.filter(exists) })),
  };
}

export function withoutTask(draft: DesignDraft, key: string): DesignDraft {
  const tasks = draft.tasks
    .filter((task) => task.key !== key)
    .map((task) => ({ ...task, after: task.after.filter((other) => other !== key) }));
  return { ...draft, tasks };
}

export function withNewTask(draft: DesignDraft): DesignDraft {
  const key = newKey("T", draft.tasks);
  const task = { key, title: "", description: "", files: [], after: [] };
  return { ...draft, tasks: [...draft.tasks, task] };
}

export function withNewInterface(draft: DesignDraft): DesignDraft {
  const key = newKey("interface", draft.interfaces);
  const item = { key, file: null, module: "", description: "", signatures: "" };
  return { ...draft, interfaces: [...draft.interfaces, item] };
}

/** Every task that has to finish before this one, directly or through other tasks. */
function allBefore(key: string, tasks: TaskDraft[]): Set<string> {
  const found = new Set<string>();
  const open = [key];
  for (let next = open.pop(); next !== undefined; next = open.pop()) {
    for (const other of tasks.find((task) => task.key === next)?.after ?? []) {
      if (!found.has(other)) open.push(other);
      found.add(other);
    }
  }
  return found;
}

/** Errors are named after a part of the design, after the key of a file or interface, or after
 * the key of a task and one of its fields. */
export function validate(draft: DesignDraft): Errors {
  const errors: Errors = {};
  const design = toDesign(draft);
  if (design.stack === "") errors.stack = "Say which language and libraries to use.";

  const seen = new Set<string>();
  for (const { key, text } of draft.files) {
    if (text.trim() === "") continue;
    const path = cleanPath(text);
    if (path === null) errors[key] = "Use a path inside the project, such as src/app.py.";
    else if (seen.has(path)) errors[key] = "This file is already in the list.";
    else if (design.file_tree.some((other) => other.startsWith(`${path}/`))) {
      errors[key] = "Other files use this name as their folder. Rename or remove it.";
    }
    if (path !== null) seen.add(path);
  }

  draft.interfaces.filter(isFilled).forEach(({ key }, index) => {
    if (design.interfaces[index]?.module.trim() === "") errors[key] = "Choose a file.";
  });

  const command = design.test_command;
  if (command === "" || SHELL_OPERATORS.some((operator) => command.includes(operator))) {
    errors.testCommand = TEST_COMMAND_RULE;
  }

  if (design.tasks.length === 0) errors.tasks = "Add at least one task.";
  for (const { id, title, description, owned_files } of design.tasks) {
    if (title === "") errors[`${id} title`] = "Give the task a name.";
    if (description === "") errors[`${id} description`] = "Say what has to be done.";
    if (owned_files.length === 0) errors[`${id} files`] = "Choose at least one file.";
  }

  const before = new Map(draft.tasks.map(({ key }) => [key, allBefore(key, draft.tasks)]));
  const looped = draft.tasks.find(({ key }) => before.get(key)?.has(key));
  if (looped) {
    const names = draft.tasks
      .filter(({ key }) => before.get(looped.key)?.has(key) && before.get(key)?.has(looped.key))
      .map(taskName);
    errors[`${looped.key} after`] =
      `These tasks wait for each other, so none of them could start: ${names.join(", ")}.`;
  }
  return errors;
}

export function taskName({ title }: { title: string }): string {
  return title.trim() === "" ? "Unnamed task" : title.trim();
}

/** The tasks in the order they can be done: each stage needs only the stages before it. */
export function taskStages(tasks: TaskPlan[]): TaskPlan[][] {
  const stages: TaskPlan[][] = [];
  const placed = new Set<string>();
  while (placed.size < tasks.length) {
    const stage = tasks.filter(
      ({ id, depends_on }) => !placed.has(id) && depends_on.every((other) => placed.has(other)),
    );
    // The server only accepts designs without loops.
    if (stage.length === 0) throw new Error("The design's tasks wait for each other");
    for (const { id } of stage) placed.add(id);
    stages.push(stage);
  }
  return stages;
}
