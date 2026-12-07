// The share of the budget from which the user is warned.
const CLOSE_TO_BUDGET = 0.8;

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export function CostMeter({ cost, budget }: { cost: number; budget: number }) {
  const share = cost / budget;
  // The server stops a run once its cost is above the budget.
  const level = cost > budget ? "over" : share >= CLOSE_TO_BUDGET ? "close" : "fine";
  const text = `${dollars.format(cost)} of ${dollars.format(budget)}`;
  return (
    <div className={`cost cost-${level}`}>
      <dt>Cost so far</dt>
      <dd>
        {text}
        <div
          className="cost-bar"
          role="meter"
          aria-label="Budget used"
          aria-valuemin={0}
          aria-valuemax={budget}
          aria-valuenow={Math.min(cost, budget)}
          aria-valuetext={text}
        >
          <div style={{ width: `${Math.min(share, 1) * 100}%` }} />
        </div>
        <p className="cost-warning" role="status">
          {level === "close" && "Most of your budget is used."}
          {level === "over" && "Your budget is used up."}
        </p>
      </dd>
    </div>
  );
}
