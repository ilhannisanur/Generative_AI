import { api } from "./client";
import type { components } from "./schema";

export type RunCreate = components["schemas"]["RunCreate"];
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
