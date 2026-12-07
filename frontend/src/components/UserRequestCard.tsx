import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { DecisionError, type Design, sendAnswers, sendApproval, type Spec } from "../api/runs";
import type { UserRequest } from "../run/timeline";
import { REQUESTS } from "../run/wording";
import { DesignDialog } from "./DesignDialog";
import { QuestionsDialog } from "./QuestionsDialog";
import { SpecDialog } from "./SpecDialog";

// While past events replay, a request the user already handled is there for a moment.
const SHOW_AFTER_MS = 300;

/** What each dialog needs to open, close and send. */
export type Sending = {
  open: boolean;
  onClose: () => void;
  pending: boolean;
  failure: string | null;
  /** The server found a problem in the user's changes. */
  rejected: boolean;
  /** Call when the user changes something, so an old failure goes away. */
  onEdit: () => void;
};

function failureText(error: Error | null): string | null {
  if (!error) return null;
  if (!(error instanceof DecisionError) || error.unreachable) {
    return "We couldn't reach the server. Check that it is running, then try again.";
  }
  return error.rejected
    ? "The team can't work with these changes. Check them, then try again."
    : "The server couldn't save this. Try again in a moment.";
}

type Props = { runId: string; request: UserRequest; spec: Spec | null; design: Design | null };

/** Asks the user for what the run is waiting for. Give each request its own card
 * (`key={request.key}`). */
export function UserRequestCard({ runId, request, spec, design }: Props) {
  const queryClient = useQueryClient();
  const [ready, setReady] = useState(false);
  const [open, setOpen] = useState(true);
  const send = useMutation({
    mutationFn: (deliver: () => Promise<void>) => deliver(),
    // The server runs on this machine, so being offline must not hold the request back.
    networkMode: "always",
    onError: (error) => {
      if (error instanceof DecisionError && error.outdated) {
        void queryClient.invalidateQueries({ queryKey: ["run", runId] });
      }
    },
  });

  useEffect(() => {
    const timer = window.setTimeout(() => setReady(true), SHOW_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, []);

  const refusal = send.error instanceof DecisionError ? send.error : null;
  // Once it is handled, here or in another window, the event that says so is on its way.
  if (!ready || send.isSuccess || refusal?.outdated) return null;

  const { title, text, action } = REQUESTS[request.kind];
  const failure = failureText(send.error);
  const final = request.kind === "final";
  const sending: Sending = {
    open,
    onClose: () => setOpen(false),
    pending: send.isPending,
    failure,
    rejected: refusal?.rejected ?? false,
    onEdit: () => {
      // Resetting while a request is in flight would allow a second one.
      if (send.isError) send.reset();
    },
  };

  return (
    <section className="request" aria-labelledby="request-title">
      <h2 id="request-title">{title}</h2>
      <p>{text}</p>
      {final && failure && (
        <p className="form-failure" role="alert">
          {failure}
        </p>
      )}
      <button
        type="button"
        className="button-primary"
        disabled={send.isPending}
        onClick={() =>
          final ? send.mutate(() => sendApproval(runId, { gate: "final" })) : setOpen(true)
        }
      >
        {send.isPending ? "Sending…" : action}
      </button>

      {request.kind === "answers" && (
        <QuestionsDialog
          {...sending}
          questions={request.questions}
          onSend={(answers) => send.mutate(() => sendAnswers(runId, answers))}
        />
      )}
      {request.kind === "spec" && spec && (
        <SpecDialog
          {...sending}
          spec={spec}
          onApprove={(edited_spec) =>
            send.mutate(() => sendApproval(runId, { gate: "spec", edited_spec }))
          }
        />
      )}
      {request.kind === "design" && design && (
        <DesignDialog
          {...sending}
          design={design}
          onApprove={(edited_design) =>
            send.mutate(() => sendApproval(runId, { gate: "design", edited_design }))
          }
        />
      )}
    </section>
  );
}
