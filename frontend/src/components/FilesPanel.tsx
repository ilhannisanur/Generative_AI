import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchFile, fetchFiles, fetchStepDiff, WorkspaceError } from "../api/runs";
import type { Step } from "../run/timeline";
import { CodeViewer } from "./CodeViewer";
import { DiffView } from "./DiffView";
import { FileTree } from "./FileTree";
import { Skeleton } from "./Skeleton";

// The server runs on this machine, and each retry would start a container to read the files,
// so failures are retried only when the user asks.
const REQUEST = { networkMode: "always", retry: false } as const;

type Props = { runId: string; steps: Step[]; ended: boolean };

export function FilesPanel({ runId, steps, ended }: Props) {
  const [view, setView] = useState<"files" | "changes">("files");
  // Kept here so that the open file and step survive switching between the two views.
  const [file, setFile] = useState<string | null>(null);
  const [step, setStep] = useState<number | null>(null);
  // Files change when a step is saved, and once more if the run stops in the middle of one.
  const version = `${steps.length}-${ended}`;

  return (
    <section aria-labelledby="files-title">
      <div className="files-header">
        <h2 id="files-title" className="section-title">
          Project files
        </h2>
        <div className="switch" role="group" aria-label="What to show">
          <button type="button" aria-pressed={view === "files"} onClick={() => setView("files")}>
            Files
          </button>
          <button
            type="button"
            aria-pressed={view === "changes"}
            onClick={() => setView("changes")}
          >
            Changes by step
          </button>
        </div>
      </div>
      {view === "files" ? (
        <Files
          runId={runId}
          version={version}
          working={!ended && steps.length === 0}
          selected={file}
          onSelect={setFile}
        />
      ) : (
        <Changes
          runId={runId}
          steps={steps}
          ended={ended}
          chosen={step}
          onChoose={setStep}
        />
      )}
    </section>
  );
}

type FilesProps = {
  runId: string;
  version: string;
  /** The team is still on its first step. */
  working: boolean;
  selected: string | null;
  onSelect: (path: string) => void;
};

function Files({ runId, version, working, selected, onSelect }: FilesProps) {
  const files = useQuery({
    ...REQUEST,
    queryKey: ["files", runId, version],
    queryFn: () => fetchFiles(runId),
    placeholderData: keepPreviousData,
  });

  const waiting = <p className="run-empty">Files appear here after the first step is saved.</p>;
  if (!files.data) {
    if (!files.isError) {
      return <Skeleton label="Loading the files…" lines={6} className="skeleton-panel" />;
    }
    // Not found: the project has no workspace, either not yet or not at all.
    if (files.error instanceof WorkspaceError && files.error.status === 404) {
      return working ? waiting : <p className="run-empty">This project has no files.</p>;
    }
    return <Failure error={files.error} retry={() => void files.refetch()} />;
  }
  if (files.data.length === 0) {
    return working ? waiting : <p className="run-empty">This project has no files.</p>;
  }

  const exists = files.data.some((entry) => entry.path === selected);
  return (
    <div className="browser">
      <nav className="browser-list" aria-label="Files">
        <FileTree entries={files.data} selected={selected} onSelect={onSelect} />
      </nav>
      <div className="browser-view">
        {selected !== null && exists ? (
          <OpenFile runId={runId} path={selected} version={version} />
        ) : (
          <p className="viewer-message">Choose a file to read it.</p>
        )}
      </div>
    </div>
  );
}

function OpenFile({ runId, path, version }: { runId: string; path: string; version: string }) {
  const file = useQuery({
    ...REQUEST,
    queryKey: ["file", runId, path, version],
    queryFn: () => fetchFile(runId, path),
    // Keeps the old text on screen while a newer one loads, but never another file's.
    placeholderData: (previous) => (previous?.path === path ? previous : undefined),
  });

  if (!file.data) {
    if (file.isError) return <Failure error={file.error} retry={() => void file.refetch()} />;
    return <p className="viewer-message">Opening the file…</p>;
  }
  return (
    <>
      {file.data.truncated && (
        <p className="viewer-warning">This file is very long, so only its beginning is shown.</p>
      )}
      <CodeViewer path={path} content={file.data.content} />
    </>
  );
}

type ChangesProps = Props & { chosen: number | null; onChoose: (key: number) => void };

function Changes({ runId, steps, ended, chosen, onChoose }: ChangesProps) {
  // Without a choice, the newest step is shown, also when another one arrives.
  const step = steps.find((item) => item.key === chosen) ?? steps.at(-1);

  if (!step) {
    return (
      <p className="run-empty">
        {ended
          ? "The project ended before any changes were saved."
          : "Changes appear here after the first step is saved."}
      </p>
    );
  }
  return (
    <div className="browser">
      <nav className="browser-list" aria-label="Steps">
        <ol className="tree">
          {steps.map((item) => (
            <li key={item.key}>
              <button
                type="button"
                className="pick pick-step"
                aria-current={item.key === step.key}
                onClick={() => onChoose(item.key)}
              >
                <span>{item.author}</span>
                {item.title}
              </button>
            </li>
          ))}
        </ol>
      </nav>
      {/* A new element per step, so that each one opens at its top. */}
      <div key={step.key} className="browser-view browser-view-scroll">
        <Diff runId={runId} step={step} />
      </div>
    </div>
  );
}

function Diff({ runId, step }: { runId: string; step: Step }) {
  const diff = useQuery({
    ...REQUEST,
    queryKey: ["diff", runId, step.commit],
    queryFn: () => fetchStepDiff(runId, step.commit),
    // A saved step never changes.
    staleTime: Infinity,
  });

  return (
    <>
      {step.summary !== "" && <p className="step-summary">{step.summary}</p>}
      {diff.data ? (
        <>
          {diff.data.truncated && (
            <p className="viewer-warning">
              These changes are very long, so their middle part is left out.
            </p>
          )}
          <DiffView diff={diff.data.diff} />
        </>
      ) : diff.isError ? (
        <Failure error={diff.error} retry={() => void diff.refetch()} />
      ) : (
        <Skeleton label="Loading the changes…" lines={6} className="skeleton-code" />
      )}
    </>
  );
}

function Failure({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <div className="viewer-message" role="alert">
      <p>
        {error instanceof WorkspaceError
          ? error.message
          : "We couldn't reach the server. Check that it is running."}
      </p>
      {/* A refusal such as "this is a binary file" would only be repeated. */}
      {!(error instanceof WorkspaceError && error.status === 400) && (
        <button type="button" className="pick" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  );
}
