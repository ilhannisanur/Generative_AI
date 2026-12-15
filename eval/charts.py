"""Draw the report charts from the evaluation CSV that run_eval.py writes.

Writes three PNG files next to the CSV, one bar per mode: the mean hidden-test pass rate,
the mean cost per run, and the mean fix rounds to green over the runs whose tests went
green. Each bar is labelled with its value and its number of runs. Needs matplotlib, which
the backend does not depend on: see eval/README.md for the command.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from run_eval import DEFAULT_CSV, MODES, EvalRow, read_rows


@dataclass(frozen=True)
class ModeSummary:
    mode: str
    runs: int
    pass_rate: float
    cost_usd: float
    green_runs: int
    # Mean over the green runs only; None when no run of the mode went green.
    fix_rounds_to_green: float | None


@dataclass(frozen=True)
class Chart:
    file_name: str
    title: str
    y_label: str
    field: str


CHARTS = [
    Chart("pass_rate.png", "Hidden-test pass rate per mode", "Pass rate (%)", "pass_rate"),
    Chart("cost.png", "Cost per run per mode", "US dollars", "cost_usd"),
    Chart(
        "fix_rounds.png",
        "Fix rounds to green per mode (runs whose tests went green)",
        "Fix rounds",
        "fix_rounds_to_green",
    ),
]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def summarize(rows: list[EvalRow]) -> list[ModeSummary]:
    """Means per mode, in the order of MODES, then any other mode in the CSV by name.

    Pass rates are computed per run from the raw passed and failed counts, then averaged,
    so every run weighs the same and nothing is rounded before the label.
    """
    by_mode: dict[str, list[EvalRow]] = {}
    for row in rows:
        by_mode.setdefault(row.mode, []).append(row)
    order = [mode for mode in MODES if mode in by_mode]
    order += sorted(mode for mode in by_mode if mode not in MODES)
    summaries = []
    for mode in order:
        group = by_mode[mode]
        green = [row for row in group if row.tests_green]
        summaries.append(
            ModeSummary(
                mode=mode,
                runs=len(group),
                pass_rate=100
                * sum(row.hidden_passed / (row.hidden_passed + row.hidden_failed) for row in group)
                / len(group),
                cost_usd=sum(row.cost_usd for row in group) / len(group),
                green_runs=len(green),
                fix_rounds_to_green=(
                    sum(row.fix_rounds for row in green) / len(green) if green else None
                ),
            )
        )
    return summaries


def bar_values(summaries: list[ModeSummary], field: str) -> tuple[list[float], list[str]]:
    """The bar heights and the labels above them for one chart."""
    heights: list[float] = []
    labels: list[str] = []
    for summary in summaries:
        if field == "pass_rate":
            heights.append(summary.pass_rate)
            labels.append(f"{summary.pass_rate:.0f}%")
        elif field == "cost_usd":
            heights.append(summary.cost_usd)
            labels.append(f"${summary.cost_usd:.2f}")
        elif field == "fix_rounds_to_green":
            value = summary.fix_rounds_to_green
            heights.append(0.0 if value is None else value)
            labels.append(
                "no green run"
                if value is None
                else f"{value:.1f}\n({_plural(summary.green_runs, 'green run')})"
            )
        else:
            raise ValueError(f"Unknown chart field {field!r}")
    return heights, labels


def draw(summaries: list[ModeSummary], out_dir: Path) -> list[Path]:
    import matplotlib  # type: ignore[import-not-found]

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore[import-not-found]

    mode_labels = [f"{summary.mode}\n({_plural(summary.runs, 'run')})" for summary in summaries]
    written = []
    for chart in CHARTS:
        heights, value_labels = bar_values(summaries, chart.field)
        figure, axes = plt.subplots(figsize=(6, 4), dpi=150)
        bars = axes.bar(mode_labels, heights, color="#4C72B0")
        axes.bar_label(bars, labels=value_labels)
        axes.set_title(chart.title)
        axes.set_ylabel(chart.y_label)
        if chart.field == "pass_rate":
            axes.set_ylim(0, 105)
        else:
            axes.set_ylim(0, max(heights) * 1.3 or 1)
        axes.spines[["top", "right"]].set_visible(False)
        figure.tight_layout()
        path = out_dir / chart.file_name
        figure.savefig(path)
        plt.close(figure)
        written.append(path)
    return written


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="charts.py", description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    args = parser.parse_args(argv)
    rows = read_rows(args.csv)
    if not rows:
        print(f"{args.csv} has no runs yet; run run_eval.py first.", file=sys.stderr)
        return 1
    for path in draw(summarize(rows), args.csv.parent):
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
