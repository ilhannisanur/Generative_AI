import { api } from "./client";
import type { components } from "./schema";

export type RunCreate = components["schemas"]["RunCreate"];
export type Run = components["schemas"]["Run"];
export type RunDetail = components["schemas"]["RunDetail"];
export type RunEvent = components["schemas"]["Event"];
export type Spec = components["schemas"]["Spec"];
export type Design = components["schemas"]["Design"];
export type TaskPlan = components["schemas"]["TaskPlan"];
export type Question = components["schemas"]["ClarifyingQuestion"];
export type Answer = components["schemas"]["Answer"];
export type Approval =
  | components["schemas"]["SpecApproval"]
  | components["schemas"]["DesignApproval"]
  | components["schemas"]["FinalApproval"];
export type Task = components["schemas"]["Task"];
export type TestReport = components["schemas"]["TestReport"];
export type TestFailure = components["schemas"]["TestFailure"];
export type Review = components["schemas"]["Review"];
export type ReviewComment = components["schemas"]["ReviewComment"];
export type ValidationIssue = components["schemas"]["ValidationError"];
export type FileEntry = components["schemas"]["FileEntry"];
export type FileContent = components["schemas"]["FileContent"];
export type StepDiff = components["schemas"]["StepDiff"];

/** The server refused the request. `issues` names the rejected fields, when it said which. */
export class CreateRunError extends Error {
  constructor(readonly issues: ValidationIssue[]) {
    super("The server did not create the run");
  }
}

export async function createRun(body: RunCreate): Promise<Run> {
  const { data, error } = await api.POST("/api/runs", { body });
  if (data) return data;
  // Only a 422 lists the rejected fields; other errors may carry text, null or no body at all.
  const detail: unknown = error?.detail;
  throw new CreateRunError(Array.isArray(detail) ? detail : []);
}

/** The run, or null when the server has no run with this ID. */
export async function fetchRun(id: string): Promise<RunDetail | null> {
  const { data, response } = await api.GET("/api/runs/{run_id}", {
    params: { path: { run_id: id } },
  });
  if (data) return data;
  if (response.status === 404) return null;
  throw new Error(`Loading the run failed with status ${response.status}`);
}

/** Every run, newest first. */
export async function fetchRuns(): Promise<Run[]> {
  const { data, response } = await api.GET("/api/runs");
  if (data) return data;
  throw new Error(`Loading the runs failed with status ${response.status}`);
}

/** The server did not take the user's approval, answers or cancellation. */
export class DecisionError extends Error {
  /** The run no longer waits for this decision, or no longer exists. */
  readonly outdated: boolean;
  /** The edited plan or design breaks a rule. */
  readonly rejected: boolean;
  /** The proxy in front of the server got no answer from it. */
  readonly unreachable: boolean;

  constructor(status: number) {
    super(`The server refused the decision with status ${status}`);
    this.outdated = status === 409 || status === 404;
    this.rejected = status === 400;
    this.unreachable = status === 502 || status === 504;
  }
}

export async function sendApproval(id: string, body: Approval): Promise<void> {
  const { response } = await api.POST("/api/runs/{run_id}/approvals", {
    params: { path: { run_id: id } },
    body,
  });
  if (!response.ok) throw new DecisionError(response.status);
}

export async function sendAnswers(id: string, answers: Answer[]): Promise<void> {
  const { response } = await api.POST("/api/runs/{run_id}/answers", {
    params: { path: { run_id: id } },
    body: { answers },
  });
  if (!response.ok) throw new DecisionError(response.status);
}

export async function cancelRun(id: string): Promise<void> {
  const { response } = await api.POST("/api/runs/{run_id}/cancel", {
    params: { path: { run_id: id } },
  });
  if (!response.ok) throw new DecisionError(response.status);
}

/** A project's files could not be read. The message is written for the user. */
export class WorkspaceError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/** The server explains refusals in readable text; other failures get a general sentence. */
function workspaceError(error: unknown, response: Response): WorkspaceError {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return new WorkspaceError(
    typeof detail === "string" ? detail : "The server couldn't open the project files.",
    response.status,
  );
}

export async function fetchFiles(id: string): Promise<FileEntry[]> {
  const { data, error, response } = await api.GET("/api/runs/{run_id}/files", {
    params: { path: { run_id: id } },
  });
  if (data) return data;
  throw workspaceError(error, response);
}

export async function fetchFile(id: string, path: string): Promise<FileContent> {
  const { data, error, response } = await api.GET("/api/runs/{run_id}/files/{path}", {
    params: { path: { run_id: id, path } },
  });
  if (data) return data;
  throw workspaceError(error, response);
}

export async function fetchStepDiff(id: string, commit: string): Promise<StepDiff> {
  const { data, error, response } = await api.GET("/api/runs/{run_id}/diff/{commit}", {
    params: { path: { run_id: id, commit } },
  });
  if (data) return data;
  throw workspaceError(error, response);
}

/** The project as a zip file, with the name the server gave it. */
export async function fetchArchive(id: string): Promise<{ archive: Blob; name: string }> {
  const { data, error, response } = await api.GET("/api/runs/{run_id}/download", {
    params: { path: { run_id: id } },
    parseAs: "blob",
  });
  if (!response.ok || !data) throw workspaceError(error, response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "project.zip";
  return { archive: data, name };
}
