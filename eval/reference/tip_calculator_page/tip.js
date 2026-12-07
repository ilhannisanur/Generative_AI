// Reference solution for the tip calculator page spec.

function roundCents(value) {
  return Math.round(value * 100) / 100;
}

function calculateTip(bill, tipPercent, people) {
  if (!Number.isFinite(bill) || bill < 0) {
    throw new Error("Bill must be a non-negative number");
  }
  if (!Number.isFinite(tipPercent) || tipPercent < 0 || tipPercent > 100) {
    throw new Error("Tip percent must be between 0 and 100");
  }
  if (!Number.isInteger(people) || people < 1) {
    throw new Error("People must be a whole number of at least 1");
  }
  const tip = roundCents((bill * tipPercent) / 100);
  const total = roundCents(bill + tip);
  return { tip, total, perPerson: roundCents(total / people) };
}

function formatMoney(amount) {
  return "$" + amount.toFixed(2);
}

if (typeof document !== "undefined") {
  document.getElementById("calculate").addEventListener("click", () => {
    const result = document.getElementById("result");
    const error = document.getElementById("error");
    try {
      const { tip, total, perPerson } = calculateTip(
        Number(document.getElementById("bill").value),
        Number(document.getElementById("tip-percent").value),
        Number(document.getElementById("people").value),
      );
      result.textContent =
        `Tip: ${formatMoney(tip)} | Total: ${formatMoney(total)} | ` +
        `Per person: ${formatMoney(perPerson)}`;
      error.textContent = "";
    } catch (e) {
      error.textContent = e.message;
      result.textContent = "";
    }
  });
}

if (typeof module !== "undefined") {
  module.exports = { calculateTip, formatMoney };
}
