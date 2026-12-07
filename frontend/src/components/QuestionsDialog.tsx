import { useState } from "react";

import type { Answer, Question } from "../api/runs";
import { Dialog } from "./Dialog";
import { type Errors, Field, useFocusFirstError } from "./Field";
import type { Sending } from "./UserRequestCard";

// Mirrors Answer on the server, which counts an emoji as one character.
const ANSWER_MAX = 2000;

type Props = Sending & { questions: Question[]; onSend: (answers: Answer[]) => void };

export function QuestionsDialog({ questions, onSend, ...sending }: Props) {
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Errors>({});
  const fields = useFocusFirstError(errors);

  function submit() {
    const answers = questions
      .map(({ id }) => ({ question_id: id, text: (texts[id] ?? "").trim() }))
      .filter(({ text }) => text !== "");
    const found: Errors = {};
    for (const { question_id, text } of answers) {
      if ([...text].length > ANSWER_MAX) {
        found[question_id] = `Keep the answer within ${ANSWER_MAX} characters.`;
      }
    }
    const [first] = questions;
    if (answers.length === 0 && first) found[first.id] = "Answer at least one question.";
    setErrors(found);
    if (Object.keys(found).length === 0) onSend(answers);
  }

  return (
    <Dialog
      title="Questions from the product manager"
      open={sending.open}
      onClose={sending.onClose}
      failure={sending.failure}
      actions={
        <button
          type="button"
          className="button-primary"
          disabled={sending.pending}
          onClick={submit}
        >
          {sending.pending ? "Sending…" : "Send answers"}
        </button>
      }
    >
      <div ref={fields} className="edit-form">
        <p className="field-hint">
          If you leave a question empty, the product manager decides for you.
        </p>
        {questions.map(({ id, text }) => (
          <Field
            key={id}
            label={text}
            rows={2}
            value={texts[id] ?? ""}
            error={errors[id]}
            onChange={(value) => {
              setTexts({ ...texts, [id]: value });
              setErrors({});
              sending.onEdit();
            }}
          />
        ))}
      </div>
    </Dialog>
  );
}
