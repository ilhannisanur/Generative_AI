import { type ReactNode, useEffect, useId, useRef, useState } from "react";

/** Messages by the name of the field they belong to. */
export type Errors = Record<string, string>;

/** Give the ref to the element around the fields: after a failed check, the first field with a
 * problem gets focus. The fields are not in a form, because Enter in one of them would send it. */
export function useFocusFirstError(errors: Errors) {
  const fields = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (Object.keys(errors).length > 0) {
      fields.current?.querySelector<HTMLElement>("[data-invalid]")?.focus();
    }
  }, [errors]);
  return fields;
}

/** Marks a field with a problem, for screen readers and for `useFocusFirstError`. */
export function invalid(error: string | undefined) {
  return error === undefined ? {} : { "aria-invalid": true, "data-invalid": true };
}

type FieldProps = {
  label: string;
  value: string;
  onChange: (value: string) => void;
  error?: string | undefined;
  /** More than one row makes it a text area. */
  rows?: number;
  code?: boolean;
};

export function Field({ label, value, onChange, error, rows = 1, code }: FieldProps) {
  const id = useId();
  const props = {
    id,
    value,
    className: code ? "code-input" : undefined,
    spellCheck: !code,
    "aria-describedby": error === undefined ? undefined : `${id}-error`,
    ...invalid(error),
  };
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {rows > 1 ? (
        <textarea {...props} rows={rows} onChange={(event) => onChange(event.target.value)} />
      ) : (
        <input {...props} onChange={(event) => onChange(event.target.value)} />
      )}
      {error !== undefined && (
        <p id={`${id}-error`} className="field-error">
          {error}
        </p>
      )}
    </div>
  );
}

type GroupProps = {
  legend: string;
  hint?: string | undefined;
  error?: string | undefined;
  children: ReactNode;
};

export function Group({ legend, hint, error, children }: GroupProps) {
  const id = useId();
  return (
    <fieldset
      className="group"
      tabIndex={error === undefined ? undefined : -1}
      data-invalid={error === undefined ? undefined : true}
      aria-describedby={error === undefined ? undefined : id}
    >
      <legend>{legend}</legend>
      {hint !== undefined && <p className="field-hint">{hint}</p>}
      {error !== undefined && (
        <p id={id} className="field-error">
          {error}
        </p>
      )}
      {children}
    </fieldset>
  );
}

/** One entry of an editable list. The key stays the same while the text changes. */
export type Row = { key: string; text: string };

/** A key like `AC4` that no entry has yet. */
export function newKey(prefix: string, taken: { key: string }[]): string {
  let number = taken.length + 1;
  while (taken.some(({ key }) => key === `${prefix}${number}`)) number += 1;
  return `${prefix}${number}`;
}

type RowsProps = {
  legend: string;
  /** What one entry is called, such as "user story". */
  noun: string;
  /** What the keys of new entries start with. */
  prefix: string;
  rows: Row[];
  onChange: (rows: Row[]) => void;
  hint?: string;
  error?: string | undefined;
  /** By the key of the entry. */
  rowErrors?: Errors;
  code?: boolean;
};

/** A list of texts the user can change, remove and add to. */
export function RowsField({
  noun,
  prefix,
  rows,
  onChange,
  rowErrors = {},
  code,
  ...group
}: RowsProps) {
  const id = useId();
  const [added, setAdded] = useState<string | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);

  function add() {
    const key = newKey(prefix, rows);
    setAdded(key);
    onChange([...rows, { key, text: "" }]);
  }

  function remove(key: string) {
    onChange(rows.filter((row) => row.key !== key));
    addButton.current?.focus({ preventScroll: true });
  }

  function change(key: string, text: string) {
    onChange(rows.map((row) => (row.key === key ? { key, text } : row)));
  }

  return (
    <Group {...group}>
      {rows.map(({ key, text }, index) => {
        const error = rowErrors[key];
        const props = {
          value: text,
          autoFocus: key === added,
          "aria-label": `${noun.charAt(0).toUpperCase()}${noun.slice(1)} ${index + 1}`,
          "aria-describedby": error === undefined ? undefined : `${id}-${key}`,
          ...invalid(error),
        };
        return (
          <div key={key} className="field row">
            {code ? (
              <input
                {...props}
                className="code-input"
                spellCheck={false}
                onChange={(event) => change(key, event.target.value)}
              />
            ) : (
              <textarea {...props} rows={2} onChange={(event) => change(key, event.target.value)} />
            )}
            <button
              type="button"
              className="button-secondary"
              aria-label={`Remove ${noun} ${index + 1}`}
              onClick={() => remove(key)}
            >
              Remove
            </button>
            {error !== undefined && (
              <p id={`${id}-${key}`} className="field-error">
                {error}
              </p>
            )}
          </div>
        );
      })}
      <button ref={addButton} type="button" className="button-secondary" onClick={add}>
        Add a {noun}
      </button>
    </Group>
  );
}

type ChecksProps = {
  legend: string;
  options: Row[];
  /** Keys of the chosen options. */
  selected: string[];
  onChange: (selected: string[]) => void;
  error?: string | undefined;
  code?: boolean;
};

/** Picks any number of the options. */
export function ChecksField({ options, selected, onChange, code, ...group }: ChecksProps) {
  function toggle(key: string, checked: boolean) {
    onChange(checked ? [...selected, key] : selected.filter((other) => other !== key));
  }

  return (
    <Group {...group}>
      <div className="checks-field">
        {options.map(({ key, text }) => (
          <label key={key} className={code ? "code-input" : undefined}>
            <input
              type="checkbox"
              checked={selected.includes(key)}
              onChange={(event) => toggle(key, event.target.checked)}
            />
            {text}
          </label>
        ))}
      </div>
    </Group>
  );
}
