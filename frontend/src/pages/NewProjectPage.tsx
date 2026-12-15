import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";

import { createRun, CreateRunError } from "../api/runs";
import { usePageTitle } from "../pageTitle";

// The limits mirror RunCreate and RunSettings on the server.
const IDEA_MIN = 10;
const IDEA_MAX = 4000;
const CONSTRAINTS_MAX = 2000;
const BUDGET_MAX = 50;

const FIELDS = ["idea", "constraints", "budget"] as const;
type Field = (typeof FIELDS)[number];
type Errors = Partial<Record<Field, string>>;

const MESSAGES: Record<Field, string> = {
  idea: `Describe your program in ${IDEA_MIN} to ${IDEA_MAX} characters.`,
  constraints: `Keep the requirements within ${CONSTRAINTS_MAX} characters.`,
  budget: `Enter an amount above 0 and no more than ${BUDGET_MAX} dollars.`,
};

// The name the server uses for each field.
const SERVER_FIELDS: Record<string, Field> = {
  idea: "idea",
  constraints: "constraints",
  budget_usd: "budget",
};

/** Counts characters the way the server does, so an emoji is one and not two. */
const length = (text: string) => [...text].length;

function validate(idea: string, constraints: string, budget: string): Errors {
  const errors: Errors = {};
  const ideaLength = length(idea.trim());
  if (ideaLength < IDEA_MIN || ideaLength > IDEA_MAX) errors.idea = MESSAGES.idea;
  if (length(constraints.trim()) > CONSTRAINTS_MAX) errors.constraints = MESSAGES.constraints;
  const amount = Number(budget);
  if (!(amount > 0 && amount <= BUDGET_MAX)) errors.budget = MESSAGES.budget;
  return errors;
}

function serverErrors(error: Error | null): Errors {
  const errors: Errors = {};
  if (!(error instanceof CreateRunError)) return errors;
  for (const issue of error.issues) {
    const field = SERVER_FIELDS[String(issue.loc.at(-1))];
    if (field) errors[field] = MESSAGES[field];
  }
  return errors;
}

function focusFirst(errors: Errors) {
  const first = FIELDS.find((field) => errors[field]);
  if (first) document.getElementById(first)?.focus();
}

export function NewProjectPage() {
  usePageTitle("New project");
  const navigate = useNavigate();
  const [idea, setIdea] = useState("");
  const [constraints, setConstraints] = useState("");
  const [budget, setBudget] = useState("5");
  const [autoApprove, setAutoApprove] = useState(false);
  const [engineers, setEngineers] = useState(2);
  const [rounds, setRounds] = useState(3);
  const [clientErrors, setClientErrors] = useState<Errors>({});

  const create = useMutation({
    mutationFn: createRun,
    // The server runs on this machine, so being offline must not hold the request back.
    networkMode: "always",
    onSuccess: (run) => navigate(`/runs/${run.id}`),
    onError: (error) => focusFirst(serverErrors(error)),
  });

  const rejected = serverErrors(create.error);
  const errors: Errors = { ...rejected, ...clientErrors };

  let failure: string | null = null;
  if (create.error && Object.keys(rejected).length === 0) {
    failure =
      create.error instanceof CreateRunError
        ? "The server couldn't start your project. Try again in a moment."
        : "We couldn't reach the server. Check that it is running, then try again.";
  }

  function edit(field: Field, set: (value: string) => void) {
    return (value: string) => {
      set(value);
      setClientErrors((current) => ({ ...current, [field]: undefined }));
      // Resetting while a request is in flight would re-enable the button and allow a second run.
      if (create.isError) create.reset();
    };
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const found = validate(idea, constraints, budget);
    setClientErrors(found);
    if (Object.keys(found).length > 0) {
      focusFirst(found);
      return;
    }
    create.mutate({
      idea: idea.trim(),
      constraints: constraints.trim(),
      settings: {
        auto_approve: autoApprove,
        budget_usd: Number(budget),
        max_parallel_engineers: engineers,
        max_iterations: rounds,
      },
    });
  }

  return (
    <>
      <section className="intro">
        <h1>What should the team build?</h1>
        <p className="lede">
          A few sentences are enough. Small command-line tools and libraries work best.
        </p>
      </section>

      <div className="new-project">
        <form className="project-form" onSubmit={submit} noValidate>
          <TextArea
            id="idea"
            label="Your idea"
            hint="For example: a command-line to-do list that saves tasks to a file."
            rows={6}
            value={idea}
            max={IDEA_MAX}
            error={errors.idea}
            onChange={edit("idea", setIdea)}
            required
          />

          <TextArea
            id="constraints"
            label="Requirements (optional)"
            hint="Language, libraries to avoid, anything the team must respect."
            rows={3}
            value={constraints}
            max={CONSTRAINTS_MAX}
            error={errors.constraints}
            onChange={edit("constraints", setConstraints)}
          />

          <div className="field field-narrow">
            <label htmlFor="budget">Spending limit in US dollars</label>
            <input
              id="budget"
              type="number"
              inputMode="decimal"
              min="0"
              max={BUDGET_MAX}
              step="any"
              value={budget}
              onChange={(event) => edit("budget", setBudget)(event.target.value)}
              aria-invalid={errors.budget !== undefined}
              aria-describedby="budget-help"
            />
            <p id="budget-help" className={errors.budget ? "field-error" : "field-hint"}>
              {errors.budget ?? "The team stops when the cost reaches this amount."}
            </p>
          </div>

          <label className="toggle">
            <input
              type="checkbox"
              checked={autoApprove}
              onChange={(event) => setAutoApprove(event.target.checked)}
            />
            <span>
              Continue without asking me
              <span className="field-hint">
                Skips your approval of the plan and the design before coding starts.
              </span>
            </span>
          </label>

          <details className="advanced">
            <summary>Advanced settings</summary>
            <div className="advanced-body">
              <Choice
                id="engineers"
                label="Engineers working at once"
                value={engineers}
                max={4}
                onChange={setEngineers}
              />
              <Choice
                id="rounds"
                label="Rounds of testing and fixing"
                value={rounds}
                max={5}
                onChange={setRounds}
              />
            </div>
          </details>

          {failure && (
            <p className="form-failure" role="alert">
              {failure}
            </p>
          )}

          <button type="submit" className="button-primary" disabled={create.isPending}>
            {create.isPending ? "Starting…" : "Start building"}
          </button>
        </form>
        <Guide />
      </div>
    </>
  );
}

/** What happens after the form is sent, and how to describe a program well. */
function Guide() {
  return (
    <aside className="guide" aria-labelledby="guide-title">
      <h2 id="guide-title">How it works</h2>
      <ol className="guide-steps">
        <li>The product manager turns your idea into a plan. You can read and edit it.</li>
        <li>The architect splits the work, and the engineers write the code.</li>
        <li>The tester and the reviewer check it and send problems back for fixing.</li>
        <li>You accept the result and download the finished project.</li>
      </ol>
      <h3>Writing a good idea</h3>
      <ul className="guide-tips">
        <li>Say what goes in and what comes out.</li>
        <li>Name the main commands or functions.</li>
        <li>Keep it to one small tool or library.</li>
      </ul>
    </aside>
  );
}

type TextAreaProps = {
  id: Field;
  label: string;
  hint: string;
  rows: number;
  value: string;
  max: number;
  error: string | undefined;
  onChange: (value: string) => void;
  required?: boolean;
};

function TextArea({ id, label, hint, rows, value, max, error, onChange, required }: TextAreaProps) {
  const count = length(value.trim());
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <textarea
        id={id}
        rows={rows}
        value={value}
        required={required}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={error !== undefined}
        aria-describedby={`${id}-help ${id}-count`}
      />
      <div className="field-footer">
        <p id={`${id}-help`} className={error ? "field-error" : "field-hint"}>
          {error ?? hint}
        </p>
        <p id={`${id}-count`} className={`field-count ${count > max ? "field-error" : "field-hint"}`}>
          {count} / {max}
        </p>
      </div>
    </div>
  );
}

type ChoiceProps = {
  id: string;
  label: string;
  value: number;
  max: number;
  onChange: (value: number) => void;
};

function Choice({ id, label, value, max, onChange }: ChoiceProps) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(event) => onChange(Number(event.target.value))}>
        {Array.from({ length: max }, (_, index) => index + 1).map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    </div>
  );
}
