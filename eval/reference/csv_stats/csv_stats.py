"""Reference solution for the CSV statistics spec."""

import csv
import statistics
import sys
from pathlib import Path

STAT_NAMES = ("count", "mean", "median", "min", "max", "stdev")


def _as_float(cell: str) -> float | None:
    try:
        return float(cell)
    except ValueError:
        return None


def summarize(path: str) -> dict[str, dict[str, float]]:
    file = Path(path)
    if not file.is_file():
        raise FileNotFoundError(path)
    with file.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        raise ValueError(f"empty file: {path}")
    header, body = rows[0], rows[1:]
    result: dict[str, dict[str, float]] = {}
    for index, name in enumerate(header):
        cells = [row[index].strip() for row in body if index < len(row) and row[index].strip()]
        values = [_as_float(cell) for cell in cells]
        if not values or any(value is None for value in values):
            continue
        numbers = [value for value in values if value is not None]
        result[name] = {
            "count": float(len(numbers)),
            "mean": statistics.fmean(numbers),
            "median": float(statistics.median(numbers)),
            "min": min(numbers),
            "max": max(numbers),
            "stdev": statistics.stdev(numbers) if len(numbers) > 1 else 0.0,
        }
    return result


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python csv_stats.py <file>", file=sys.stderr)
        return 2
    path = argv[0]
    try:
        summary = summarize(path)
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        return 1
    except ValueError:
        print(f"Error: empty file: {path}", file=sys.stderr)
        return 1
    if not summary:
        print("No numeric columns.")
    for name, stats in summary.items():
        values = " ".join(
            f"{stat}={int(stats[stat])}" if stat == "count" else f"{stat}={stats[stat]:.2f}"
            for stat in STAT_NAMES
        )
        print(f"{name}: {values}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
