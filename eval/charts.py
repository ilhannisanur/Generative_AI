"""Draw the report charts from the evaluation CSV that run_eval.py writes.

Writes three PNG files next to the CSV: the mean hidden-test pass rate, the mean cost and
the mean number of fix rounds per mode, each bar labelled with its value and run count.
Needs matplotlib, which the backend does not depend on: see eval/README.md for the command.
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
    fix_rounds: float


@dataclass(frozen=True)
class Chart:
    file_name: str
    title: str
    y_label: str
    field: str
    value_format: str


CHARTS = [
    Chart(
        "pass_rate.png", "Hidden-test pass rate per mode", "Pass rate (%)", "pass_rate", "{:.0f}%"
    ),
    Chart("cost.png", "Cost per run per mode", "US dollars", "cost_usd", "${:.2f}"),
    Chart("fix_rounds.png", "Fix rounds per run per mode", "Fix rounds", "fix_rounds", "{:.1f}"),
]


def summarize(rows: list[EvalRow]) -> list[ModeSummary]:
    """Means per mode, in the order of MODES, then any other mode in the CSV by name."""
    by_mode: dict[str, list[EvalRow]] = {}
    for row in rows:
        by_mode.setdefault(row.mode, []).append(row)
    order = [mode for mode in MODES if mode in by_mode]
    order += sorted(mode for mode in by_mode if mode not in MODES)
    summaries = []
    for mode in order:
        group = by_mode[mode]
        count = len(group)
        summaries.append(
            ModeSummary(
                mode=mode,
                runs=count,
                pass_rate=100 * sum(row.hidden_pass_rate for row in group) / count,
                cost_usd=sum(row.cost_usd for row in group) / count,
                fix_rounds=sum(row.fix_rounds for row in group) / count,
            )
        )
    return summaries


def draw(summaries: list[ModeSummary], out_dir: Path) -> list[Path]:
    import matplotlib  # type: ignore[import-not-found]

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore[import-not-found]

    labels = [
        f"{summary.mode}\n({summary.runs} run{'' if summary.runs == 1 else 's'})"
        for summary in summaries
    ]
    written = []
    for chart in CHARTS:
        values = [getattr(summary, chart.field) for summary in summaries]
        figure, axes = plt.subplots(figsize=(6, 4), dpi=150)
        bars = axes.bar(labels, values, color="#4C72B0")
        axes.bar_label(bars, labels=[chart.value_format.format(value) for value in values])
        axes.set_title(chart.title)
        axes.set_ylabel(chart.y_label)
        if chart.field == "pass_rate":
            axes.set_ylim(0, 105)
        else:
            axes.set_ylim(0, max(values) * 1.2 or 1)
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
