import { api } from "./client";
import type { components } from "./schema";

export type RunCreate = components["schemas"]["RunCreate"];
export type RunDetail = components["schemas"]["RunDetail"];
export type RunEvent = components["schemas"]["Event"];
export type ValidationIssue = components["schemas"]["ValidationError"];

/** The server refused the request. `issues` names the rejected fields, when it said which. */
export class CreateRunError extends Error {
  constructor(readonly issues: ValidationIssue[]) {
    super("The server did not create the run");
  }
}

export async function createRun(body: RunCreate): Promise<components["schemas"]["Run"]> {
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
