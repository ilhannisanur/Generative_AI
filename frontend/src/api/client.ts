import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export const api = createClient<paths>({ baseUrl: "" });

export type HealthStatus = components["schemas"]["HealthStatus"];

/** Readiness of storage and the sandbox. The server answers 503 with the same body when
 * something is not ready, so both outcomes resolve; only an unreachable server throws. */
export async function fetchHealth(): Promise<HealthStatus> {
  const { data, error } = await api.GET("/api/health");
  const body = data ?? error;
  if (!body) throw new Error("The server sent an empty health response");
  return body;
}
