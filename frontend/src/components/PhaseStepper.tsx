import { type EndStatus, type Phase, STEPS } from "../run/wording";

type Props = { phase: Phase; fixRound: number; maxFixRounds: number; end: EndStatus | null };

export function PhaseStepper({ phase, fixRound, maxFixRounds, end }: Props) {
  const current = STEPS.findIndex(([step]) => step === phase);

  function stepState(index: number) {
    if (end === "succeeded" || index < current) return { name: "done", text: "Completed" };
    if (index > current) return { name: "next", text: "Not started" };
    return end ? { name: "stopped", text: "Stopped here" } : { name: "current", text: "Now" };
  }

  return (
    <section aria-label="Steps of the project" className="stepper">
      <ol>
        {STEPS.map(([step, label], index) => {
          const { name, text } = stepState(index);
          return (
            <li
              key={step}
              className={`step step-${name}`}
              aria-current={name === "current" ? "step" : undefined}
            >
              {label}{" "}
              <span className={name === "stopped" ? "step-note" : "visually-hidden"}>{text}</span>
            </li>
          );
        })}
      </ol>
      {fixRound > 0 && phase !== "done" && !end && (
        <p className="stepper-round">
          Fix round {fixRound} of {maxFixRounds}
        </p>
      )}
    </section>
  );
}
