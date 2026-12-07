import { useEffect, useReducer, useRef, useState } from "react";

import type { RunEvent } from "../api/runs";
import { applyEvents, EMPTY_TIMELINE, type Timeline } from "./timeline";

/** `missing`: the server has no such run. */
export type Connection = "connecting" | "live" | "reconnecting" | "missing";

// Events are applied in groups, so replaying a long run doesn't render once per event.
const APPLY_EVERY_MS = 50;
const FIRST_RETRY_MS = 500;
const MAX_RETRY_MS = 10_000;
// The server closes the connection with this code when the run does not exist.
const RUN_NOT_FOUND = 4404;

/** The run's timeline, kept up to date over a WebSocket until the run ends. After a lost
 * connection it continues from the last event it received. Give each run its own component
 * (`key={runId}`): the timeline is not reset when `runId` changes. */
export function useRunEvents(runId: string): { timeline: Timeline; connection: Connection } {
  const [timeline, apply] = useReducer(applyEvents, EMPTY_TIMELINE);
  const [connection, setConnection] = useState<Connection>("connecting");
  const lastSeq = useRef(0);
  const ended = useRef(false);

  useEffect(() => {
    let socket: WebSocket | undefined;
    let retryTimer: number | undefined;
    let applyTimer: number | undefined;
    let retryDelay = FIRST_RETRY_MS;
    let received: RunEvent[] = [];

    function applyReceived() {
      window.clearTimeout(applyTimer);
      applyTimer = undefined;
      if (received.length > 0) apply(received);
      received = [];
    }

    function connect() {
      const origin = window.location.origin.replace(/^http/, "ws");
      const path = `/api/runs/${encodeURIComponent(runId)}/events`;
      socket = new WebSocket(`${origin}${path}?after_seq=${lastSeq.current}`);
      socket.onopen = () => setConnection("live");
      socket.onmessage = (message: MessageEvent<string>) => {
        const event = JSON.parse(message.data) as RunEvent;
        if (event.seq <= lastSeq.current) return;
        // Only an event proves the connection works; the server may accept it and then fail.
        retryDelay = FIRST_RETRY_MS;
        lastSeq.current = event.seq;
        const { type } = event.payload;
        ended.current = type === "run_finished" || type === "run_failed";
        received.push(event);
        applyTimer ??= window.setTimeout(applyReceived, APPLY_EVERY_MS);
      };
      socket.onclose = ({ code }) => {
        if (ended.current) return;
        if (code === RUN_NOT_FOUND) {
          setConnection("missing");
          return;
        }
        setConnection("reconnecting");
        retryTimer = window.setTimeout(connect, retryDelay);
        retryDelay = Math.min(retryDelay * 2, MAX_RETRY_MS);
      };
    }

    if (!ended.current) connect();
    return () => {
      window.clearTimeout(retryTimer);
      if (socket) {
        socket.onopen = socket.onmessage = socket.onclose = null;
        socket.close();
      }
      // `lastSeq` already counts these events, so the server would not send them again.
      applyReceived();
    };
  }, [runId]);

  return { timeline, connection };
}
