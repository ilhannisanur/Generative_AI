import { useId, useMemo, useState } from "react";

import type { Design } from "../api/runs";
import {
  type DesignDraft,
  type InterfaceDraft,
  type TaskDraft,
  taskName,
  taskStages,
  TEST_COMMAND_RULE,
  toDesign,
  toDraft,
  validate,
  withFiles,
  withNewInterface,
  withNewTask,
  withoutTask,
} from "../run/designDraft";
import { projectPath } from "../run/wording";
import { Dialog } from "./Dialog";
import {
  ChecksField,
  type Errors,
  Field,
  Group,
  invalid,
  type Row,
  RowsField,
  useFocusFirstError,
} from "./Field";
import { Prose } from "./Prose";
import type { Sending } from "./UserRequestCard";

/** `onApprove` gets the changed design, or null when nothing was changed. */
type Props = Sending & { design: Design; onApprove: (edited: Design | null) => void };

export function DesignDialog({ design, onApprove, ...sending }: Props) {
  // Null while the user only reads.
  const [draft, setDraft] = useState<DesignDraft | null>(null);
  const [found, setFound] = useState<Errors>({});
  const { rejected } = sending;
  // Which test commands can run is the one rule that only the server checks in full.
  const errors = useMemo(
    () => (rejected ? { ...found, testCommand: TEST_COMMAND_RULE } : found),
    [found, rejected],
  );
  const fields = useFocusFirstError(errors);

  function change(next: DesignDraft | null) {
    setDraft(next);
    setFound({});
    sending.onEdit();
  }

  function approve() {
    if (!draft) {
      onApprove(null);
      return;
    }
    const problems = validate(draft);
    setFound(problems);
    if (Object.keys(problems).length > 0) return;
    const edited = toDesign(draft);
    const changed = JSON.stringify(edited) !== JSON.stringify(toDesign(toDraft(design)));
    onApprove(changed ? edited : null);
  }

  return (
    <Dialog
      title="The design"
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
            {sending.pending ? "Sending…" : draft ? "Save and approve" : "Approve the design"}
          </button>
          <button
            type="button"
            className="button-secondary"
            disabled={sending.pending}
            onClick={() => change(draft ? null : toDraft(design))}
          >
            {draft ? "Discard changes" : "Make changes"}
          </button>
        </>
      }
    >
      <div ref={fields} className="edit-form">
        {draft ? (
          <DesignFields draft={draft} errors={errors} onChange={change} />
        ) : (
          <DesignText design={design} />
        )}
      </div>
    </Dialog>
  );
}

type FieldsProps = {
  draft: DesignDraft;
  errors: Errors;
  onChange: (draft: DesignDraft) => void;
};

function DesignFields({ draft, errors, onChange }: FieldsProps) {
  const files = draft.files.filter(({ text }) => text.trim() !== "");

  function changeInterface(key: string, changes: Partial<InterfaceDraft>) {
    const interfaces = draft.interfaces.map((item) =>
      item.key === key ? { ...item, ...changes } : item,
    );
    onChange({ ...draft, interfaces });
  }

  function removeInterface(key: string) {
    onChange({ ...draft, interfaces: draft.interfaces.filter((item) => item.key !== key) });
  }

  function changeTask(key: string, changes: Partial<TaskDraft>) {
    const tasks = draft.tasks.map((task) => (task.key === key ? { ...task, ...changes } : task));
    onChange({ ...draft, tasks });
  }

  return (
    <>
      <Field
        label="Language and libraries"
        rows={2}
        value={draft.stack}
        error={errors.stack}
        onChange={(stack) => onChange({ ...draft, stack })}
      />
      <Field
        label="Test command"
        code
        value={draft.testCommand}
        error={errors.testCommand}
        onChange={(testCommand) => onChange({ ...draft, testCommand })}
      />
      <RowsField
        legend="Files"
        hint="Removing a file also removes it from the tasks, together with its interface."
        noun="file"
        prefix="file"
        code
        rows={draft.files}
        rowErrors={errors}
        onChange={(rows) => onChange(withFiles(draft, rows))}
      />

      <Group legend="Interfaces" hint="What each file offers to the rest of the program.">
        {draft.interfaces.map((item, index) => (
          <section key={item.key} className="edit-card" aria-label={`Interface ${index + 1}`}>
            <FileChoice
              item={item}
              files={files}
              error={errors[item.key]}
              onChange={(file) => changeInterface(item.key, { file })}
            />
            <Field
              label="What it is for"
              rows={2}
              value={item.description}
              onChange={(description) => changeInterface(item.key, { description })}
            />
            <Field
              label="Functions, classes or endpoints, one per line"
              rows={2}
              code
              value={item.signatures}
              onChange={(signatures) => changeInterface(item.key, { signatures })}
            />
            <button
              type="button"
              className="button-secondary"
              aria-label={`Remove interface ${index + 1}`}
              onClick={() => removeInterface(item.key)}
            >
              Remove
            </button>
          </section>
        ))}
        <button
          type="button"
          className="button-secondary"
          onClick={() => onChange(withNewInterface(draft))}
        >
          Add an interface
        </button>
      </Group>

      <Group legend="Tasks" error={errors.tasks}>
        {draft.tasks.map((task) => {
          const others = draft.tasks
            .filter(({ key }) => key !== task.key)
            .map((other) => ({ key: other.key, text: taskName(other) }));
          return (
            <section key={task.key} className="edit-card" aria-label={taskName(task)}>
              <Field
                label="Task"
                value={task.title}
                error={errors[`${task.key} title`]}
                onChange={(title) => changeTask(task.key, { title })}
              />
              <Field
                label="What has to be done"
                rows={3}
                value={task.description}
                error={errors[`${task.key} description`]}
                onChange={(description) => changeTask(task.key, { description })}
              />
              <ChecksField
                legend="Files it may create or change"
                code
                options={files}
                selected={task.files}
                error={errors[`${task.key} files`]}
                onChange={(selected) => changeTask(task.key, { files: selected })}
              />
              {others.length > 0 && (
                <ChecksField
                  legend="Starts after"
                  options={others}
                  selected={task.after}
                  error={errors[`${task.key} after`]}
                  onChange={(after) => changeTask(task.key, { after })}
                />
              )}
              <button
                type="button"
                className="button-secondary"
                aria-label={`Remove the task ${taskName(task)}`}
                onClick={() => onChange(withoutTask(draft, task.key))}
              >
                Remove
              </button>
            </section>
          );
        })}
        <button
          type="button"
          className="button-secondary"
          onClick={() => onChange(withNewTask(draft))}
        >
          Add a task
        </button>
      </Group>
    </>
  );
}

type FileChoiceProps = {
  item: InterfaceDraft;
  files: Row[];
  error: string | undefined;
  onChange: (file: string | null) => void;
};

/** The empty choice stands for what the design named, when that isn't a planned file. */
function FileChoice({ item, files, error, onChange }: FileChoiceProps) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>File</label>
      <select
        id={id}
        value={files.find(({ key }) => key === item.file)?.key ?? ""}
        onChange={(event) => onChange(event.target.value === "" ? null : event.target.value)}
        aria-describedby={error === undefined ? undefined : `${id}-error`}
        {...invalid(error)}
      >
        <option value="">
          {item.module === "" ? "Choose a file" : projectPath(item.module)}
        </option>
        {files.map(({ key, text }) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
      {error !== undefined && (
        <p id={`${id}-error`} className="field-error">
          {error}
        </p>
      )}
    </div>
  );
}

function DesignText({ design }: { design: Design }) {
  const titles = new Map(design.tasks.map((task) => [task.id, taskName(task)]));
  return (
    <div className="document">
      <p>
        <Prose text={design.stack} />
      </p>

      <h3>Tasks</h3>
      <ol className="stages">
        {taskStages(design.tasks).map((stage, index) => (
          <li key={index}>
            <h4>Step {index + 1}</h4>
            <ul>
              {stage.map((task) => (
                <li key={task.id} className="task">
                  <p className="task-title">{taskName(task)}</p>
                  <p>
                    <Prose text={task.description} />
                  </p>
                  <p className="task-note">
                    Files: <code>{task.owned_files.map(projectPath).join(", ")}</code>
                  </p>
                  {task.depends_on.length > 0 && (
                    <p className="task-note">
                      Starts after: {task.depends_on.map((id) => titles.get(id)).join(", ")}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>

      <h3>Files</h3>
      <PathTree paths={design.file_tree.map((path) => projectPath(path).split("/"))} />

      {design.interfaces.length > 0 && <h3>Interfaces</h3>}
      {design.interfaces.map(({ module, description, signatures }, index) => (
        <section key={index} className="document-interface">
          <h4>
            <code>{projectPath(module)}</code>
          </h4>
          <p>
            <Prose text={description} />
          </p>
          {signatures.length > 0 && <pre className="output">{signatures.join("\n")}</pre>}
        </section>
      ))}

      <h3>Test command</h3>
      <pre className="output">{design.test_command}</pre>
    </div>
  );
}

/** Planned files nested in their folders, folders first. Each path is given as its parts. */
function PathTree({ paths }: { paths: string[][] }) {
  const folders = new Map<string, string[][]>();
  for (const [name = "", ...inside] of paths) {
    if (name === "") continue;
    folders.set(name, [...(folders.get(name) ?? []), ...(inside.length > 0 ? [inside] : [])]);
  }
  const nodes = [...folders].sort(
    ([a, inA], [b, inB]) =>
      Number(inB.length > 0) - Number(inA.length > 0) || a.localeCompare(b),
  );
  return (
    <ul className="tree">
      {nodes.map(([name, inside]) => (
        <li key={name}>
          {inside.length > 0 ? `${name}/` : name}
          {inside.length > 0 && <PathTree paths={inside} />}
        </li>
      ))}
    </ul>
  );
}
