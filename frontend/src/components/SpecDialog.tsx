import { useState } from "react";

import type { Spec } from "../api/runs";
import { Dialog } from "./Dialog";
import { type Errors, Field, type Row, RowsField, useFocusFirstError } from "./Field";
import { Prose } from "./Prose";
import type { Sending } from "./UserRequestCard";

/** The keys of the criteria are their IDs on the server. */
type Draft = { summary: string; stories: Row[]; criteria: Row[]; outOfScope: Row[] };

function toRows(texts: string[]): Row[] {
  return texts.map((text, index) => ({ key: String(index + 1), text }));
}

function toDraft(spec: Spec): Draft {
  return {
    summary: spec.summary,
    stories: toRows(spec.user_stories),
    criteria: spec.acceptance_criteria.map(({ id, text }) => ({ key: id, text })),
    outOfScope: toRows(spec.out_of_scope),
  };
}

/** Entries left empty are dropped. */
function filled(rows: Row[]): Row[] {
  return rows
    .map(({ key, text }) => ({ key, text: text.trim() }))
    .filter(({ text }) => text !== "");
}

function toSpec(draft: Draft): Spec {
  return {
    summary: draft.summary.trim(),
    user_stories: filled(draft.stories).map(({ text }) => text),
    acceptance_criteria: filled(draft.criteria).map(({ key, text }) => ({ id: key, text })),
    out_of_scope: filled(draft.outOfScope).map(({ text }) => text),
  };
}

function validate(spec: Spec): Errors {
  const errors: Errors = {};
  if (spec.summary === "") errors.summary = "Say in a sentence or two what gets built.";
  if (spec.user_stories.length === 0) errors.stories = "Add at least one user story.";
  if (spec.acceptance_criteria.length === 0) errors.criteria = "Add at least one requirement.";
  return errors;
}

/** `onApprove` gets the changed plan, or null when nothing was changed. */
type Props = Sending & { spec: Spec; onApprove: (edited: Spec | null) => void };

export function SpecDialog({ spec, onApprove, ...sending }: Props) {
  // Null while the user only reads.
  const [draft, setDraft] = useState<Draft | null>(null);
  const [errors, setErrors] = useState<Errors>({});
  const fields = useFocusFirstError(errors);

  function change(next: Draft | null) {
    setDraft(next);
    setErrors({});
    sending.onEdit();
  }

  function approve() {
    if (!draft) {
      onApprove(null);
      return;
    }
    const edited = toSpec(draft);
    const found = validate(edited);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const changed = JSON.stringify(edited) !== JSON.stringify(toSpec(toDraft(spec)));
    onApprove(changed ? edited : null);
  }

  return (
    <Dialog
      title="The plan"
      open={sending.open}
      onClose={sending.onClose}
      view={draft ? "edit" : "read"}
      failure={sending.failure}
      actions={
        <>
          <button
            type="button"
            className="button-primary"
            disabled={sending.pending}
            onClick={approve}
          >
            {sending.pending ? "Sending…" : draft ? "Save and approve" : "Approve the plan"}
          </button>
          <button
            type="button"
            className="button-secondary"
            disabled={sending.pending}
            onClick={() => change(draft ? null : toDraft(spec))}
          >
            {draft ? "Discard changes" : "Make changes"}
          </button>
        </>
      }
    >
      <div ref={fields} className="edit-form">
        {draft ? (
          <>
            <Field
              label="Summary"
              rows={3}
              value={draft.summary}
              error={errors.summary}
              onChange={(summary) => change({ ...draft, summary })}
            />
            <RowsField
              legend="User stories"
              noun="user story"
              prefix=""
              rows={draft.stories}
              error={errors.stories}
              onChange={(stories) => change({ ...draft, stories })}
            />
            <RowsField
              legend="What it must do"
              hint="The tester checks each of these."
              noun="requirement"
              prefix="AC"
              rows={draft.criteria}
              error={errors.criteria}
              onChange={(criteria) => change({ ...draft, criteria })}
            />
            <RowsField
              legend="Not included"
              noun="line"
              prefix=""
              rows={draft.outOfScope}
              onChange={(outOfScope) => change({ ...draft, outOfScope })}
            />
          </>
        ) : (
          <SpecText spec={spec} />
        )}
      </div>
    </Dialog>
  );
}

function SpecText({ spec }: { spec: Spec }) {
  return (
    <div className="document">
      <p>
        <Prose text={spec.summary} />
      </p>
      <h3>User stories</h3>
      <ul>
        {spec.user_stories.map((story, index) => (
          <li key={index}>
            <Prose text={story} />
          </li>
        ))}
      </ul>
      <h3>What it must do</h3>
      <ol>
        {spec.acceptance_criteria.map(({ id, text }) => (
          <li key={id}>
            <Prose text={text} />
          </li>
        ))}
      </ol>
      {spec.out_of_scope.length > 0 && (
        <>
          <h3>Not included</h3>
          <ul className="document-muted">
            {spec.out_of_scope.map((text, index) => (
              <li key={index}>
                <Prose text={text} />
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
