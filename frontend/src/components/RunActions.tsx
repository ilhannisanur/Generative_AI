import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { cancelRun, DecisionError, fetchArchive, WorkspaceError } from "../api/runs";
import { Dialog } from "./Dialog";

type Props = {
  runId: string;
  /** The run is still going, so it can be cancelled. */
  cancellable: boolean;
  /** Files have been saved, so there is something to download. */
  downloadable: boolean;
  /** The team is done with the files; they will not change any more. */
  complete: boolean;
  /** The team is done and only the user's acceptance is missing. */
  awaitingAcceptance: boolean;
};

export function RunActions(props: Props) {
  const { runId, cancellable, downloadable, complete, awaitingAcceptance } = props;
  if (!cancellable && !downloadable) return null;
  return (
    <div className="run-actions">
      {downloadable && <Download runId={runId} complete={complete} />}
      {cancellable && <Cancel runId={runId} awaitingAcceptance={awaitingAcceptance} />}
    </div>
  );
}

function downloadFailure(error: Error): string {
  // 502 and 504 come from the proxy in front of a server that does not answer.
  if (!(error instanceof WorkspaceError) || error.status === 502 || error.status === 504) {
    return "We couldn't reach the server. Check that it is running, then try again.";
  }
  // The server explains that the project is too large, but not what to do about it.
  return error.status === 400
    ? `${error.message} You can still read the files at the bottom of this page.`
    : error.message;
}

function save(archive: Blob, name: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(archive);
  link.download = name;
  link.click();
  // The browser reads the file after this function returns.
  window.setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

function Download({ runId, complete }: { runId: string; complete: boolean }) {
  const download = useMutation({
    mutationFn: () => fetchArchive(runId),
    // The server runs on this machine, so being offline must not hold the request back.
    networkMode: "always",
    onSuccess: ({ archive, name }) => save(archive, name),
  });
  const label = complete ? "Download project" : "Download files so far";
  return (
    <>
      <button
        type="button"
        className="button-secondary"
        disabled={download.isPending}
        onClick={() => download.mutate()}
      >
        {download.isPending ? "Preparing the download…" : label}
      </button>
      {download.error && (
        <p className="form-failure run-actions-failure" role="alert">
          {downloadFailure(download.error)}
        </p>
      )}
    </>
  );
}

function cancelFailure(error: Error | null): string | null {
  if (!error) return null;
  if (!(error instanceof DecisionError) || error.unreachable) {
    return "We couldn't reach the server. Check that it is running, then try again.";
  }
  return error.outdated
    ? "This project has already ended, so there is nothing to cancel."
    : "The server couldn't cancel the project. Try again in a moment.";
}

function Cancel({ runId, awaitingAcceptance }: { runId: string; awaitingAcceptance: boolean }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const cancel = useMutation({
    mutationFn: () => cancelRun(runId),
    networkMode: "always",
    // Either way the run may have changed: it was cancelled, or it had already ended.
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["run", runId] }),
  });
  // After a success the event that ends the run is on its way, and removes this button.
  const sending = cancel.isPending || cancel.isSuccess;

  return (
    <>
      <button
        type="button"
        className="button-secondary"
        onClick={() => {
          if (cancel.isError) cancel.reset();
          setOpen(true);
        }}
      >
        Cancel project
      </button>
      <Dialog
        title="Cancel this project?"
        open={open}
        onClose={() => setOpen(false)}
        failure={cancelFailure(cancel.error)}
        actions={
          <>
            <button
              type="button"
              className="button-danger"
              disabled={sending}
              onClick={() => cancel.mutate()}
            >
              {sending ? "Cancelling…" : "Yes, cancel it"}
            </button>
            <button type="button" className="button-secondary" onClick={() => setOpen(false)}>
              Keep the project
            </button>
          </>
        }
      >
        <p>
          {awaitingAcceptance
            ? "The work is finished and waiting for you to accept it. Cancelling marks the project as cancelled instead."
            : "The team stops working and can't pick this project up again."}{" "}
          The saved files stay available, and the money already spent is not returned.
        </p>
      </Dialog>
    </>
  );
}
