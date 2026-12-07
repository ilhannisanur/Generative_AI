# CSV statistics tool

## Idea

A tool that reads a CSV file and prints summary statistics for every numeric column: count, mean, median, minimum, maximum and standard deviation. I want to use it from the command line and also import it from Python.

## Constraints

- Python 3.12, standard library only.
- A module `csv_stats.py` at the workspace root.
- The first row of the CSV file is the header. A column is numeric when it has at least one non-empty cell and every non-empty cell parses as a float. Empty cells are ignored. Other columns are skipped.
- `summarize(path: str) -> dict[str, dict[str, float]]` returns one entry per numeric column, in header order. Each entry has the keys `count`, `mean`, `median`, `min`, `max` and `stdev`. `stdev` is the sample standard deviation, or `0.0` when the count is 1. All values are floats, `count` included.
- `python csv_stats.py <file>` prints one line per numeric column, in header order:
  `<column>: count=<n> mean=<mean> median=<median> min=<min> max=<max> stdev=<stdev>`
  where `<n>` is an integer and every other value has exactly two decimals. With no numeric column it prints `No numeric columns.` It exits with code 0.
- A file that does not exist makes the CLI print `Error: file not found: <file>` to stderr and exit with code 1. A file without a header row prints `Error: empty file: <file>` to stderr and exits with code 1. `summarize` raises `FileNotFoundError` and `ValueError` in the same two cases.
