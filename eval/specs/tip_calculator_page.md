# Tip calculator web page

## Idea

A small web page that calculates the tip for a restaurant bill and splits the total between people. I type the bill, the tip percentage and the number of people, press a button, and see the tip, the total and what each person pays. Invalid input shows an error message instead.

## Constraints

- Plain HTML and JavaScript, no frameworks, no build step, no external files. Two files at the workspace root: `index.html` and `tip.js`.
- `index.html` is a complete HTML5 page with the title `Tip Calculator` and an `<h1>` with the same text. It contains:
  - `<input type="number" id="bill">`
  - `<input type="number" id="tip-percent" value="15">`
  - `<input type="number" id="people" value="1">`
  - a `<label>` for each of the three inputs, using its `for` attribute
  - `<button type="button" id="calculate">Calculate</button>`
  - an empty `<p id="result">` and an empty `<p id="error">`
  - `<script src="tip.js"></script>` as the last element of `<body>`
- `tip.js` defines two functions:
  - `calculateTip(bill, tipPercent, people)` takes numbers and returns `{ tip, total, perPerson }`. `tip` is `bill * tipPercent / 100`, `total` is `bill + tip`, and `perPerson` is `total / people`. Each is rounded to cents with `Math.round(value * 100) / 100` (tip and total before they are used further). It throws an `Error` with exactly these messages:
    - `Bill must be a non-negative number` when the bill is not a finite number or is below 0
    - `Tip percent must be between 0 and 100` when the tip percent is not a finite number or is outside 0 to 100
    - `People must be a whole number of at least 1` when people is not an integer or is below 1
  - `formatMoney(amount)` returns a dollar string with two decimals, such as `$1234.50` (no thousands separator).
- When `document` exists, loading `tip.js` adds a click listener to `#calculate` with `addEventListener("click", ...)`. On click it reads the three inputs' `.value`, converts each with `Number(...)`, and calls `calculateTip`. On success, it sets `#result`'s `textContent` to `Tip: $7.50 | Total: $57.50 | Per person: $28.75` (formatted with `formatMoney`) and clears `#error`. On an error, it sets `#error`'s `textContent` to the error's message and clears `#result`. The page touches the DOM only through `document.getElementById`, `addEventListener`, `.value` and `.textContent`.
- At the end of `tip.js`, when `module` exists, it exports both functions: `module.exports = { calculateTip, formatMoney }`, so they can be tested with Node.
