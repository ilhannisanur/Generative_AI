# Tip calculator web page

## Idea

A small web page that calculates the tip for a restaurant bill and splits the total between people. I type the bill, the tip percentage and the number of people, press a button, and see the tip, the total and what each person pays. Invalid input shows an error message instead.

## Constraints

- Plain HTML and JavaScript: no frameworks, build step or external files. Two files at the workspace root: `index.html` and `tip.js`.
- `index.html` is a complete HTML5 page titled `Tip Calculator`, with an `<h1>` of the same text, containing:
  - `<input type="number" id="bill">`
  - `<input type="number" id="tip-percent" value="15">`
  - `<input type="number" id="people" value="1">`
  - a `<label>` with a `for` attribute for each of the three inputs
  - `<button type="button" id="calculate">Calculate</button>`
  - an empty `<p id="result">` and an empty `<p id="error">`
  - `<script src="tip.js"></script>` as the last element of `<body>`
- `tip.js` defines two functions:
  - `calculateTip(bill, tipPercent, people)` returns `{ tip, total, perPerson }`. `tip` is `bill * tipPercent / 100`, `total` is `bill + tip`, and `perPerson` is `total / people`. Each is rounded with `Math.round(value * 100) / 100`, tip and total before further use. It throws an `Error` with exactly these messages:
    - `Bill must be a non-negative number` if the bill is not finite or below 0
    - `Tip percent must be between 0 and 100` if the tip percent is not finite or outside 0 to 100
    - `People must be a whole number of at least 1` if people is not an integer or below 1
  - `formatMoney(amount)` returns a string like `$1234.50`: two decimals, no thousands separator.
- When `document` exists, `tip.js` adds a click listener to `#calculate` with `addEventListener("click", ...)`. On click it calls `calculateTip` with `Number(...)` of each input's `.value`. On success it sets `#result`'s `textContent` to `Tip: $7.50 | Total: $57.50 | Per person: $28.75` (using `formatMoney`) and clears `#error`. On an error it sets `#error`'s `textContent` to the message and clears `#result`. It uses the DOM only through `document.getElementById`, `addEventListener`, `.value` and `.textContent`.
- When `module` exists, the end of `tip.js` sets `module.exports = { calculateTip, formatMoney }`, for Node.
