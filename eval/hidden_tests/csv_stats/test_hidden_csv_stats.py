"""Hidden acceptance tests for the CSV statistics spec. Run from the workspace root."""

import subprocess
import sys
from pathlib import Path

import pytest
from csv_stats import summarize

SCRIPT = Path.cwd() / "csv_stats.py"

SAMPLE = "name,age,score,city\nAda,36,90.5,London\nBob,25,70,Paris\nCy,,80,Rome\nDi,41,85.5,Oslo\n"


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "data.csv"
    path.write_text(content, encoding="utf-8")
    return path


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=30
    )


def test_summarize_numeric_columns_in_header_order(tmp_path: Path) -> None:
    summary = summarize(str(write(tmp_path, SAMPLE)))
    assert list(summary) == ["age", "score"]
    age = summary["age"]
    assert age["count"] == 3
    assert age["mean"] == pytest.approx(34.0)
    assert age["median"] == pytest.approx(36.0)
    assert (age["min"], age["max"]) == (25.0, 41.0)
    assert age["stdev"] == pytest.approx(8.18535277, rel=1e-6)
    score = summary["score"]
    assert score["count"] == 4
    assert score["mean"] == pytest.approx(81.5)
    assert score["median"] == pytest.approx(82.75)
    assert score["stdev"] == pytest.approx(8.78445597, rel=1e-6)


def test_summary_has_exactly_the_specified_keys(tmp_path: Path) -> None:
    summary = summarize(str(write(tmp_path, SAMPLE)))
    assert set(summary["age"]) == {"count", "mean", "median", "min", "max", "stdev"}
    assert all(isinstance(value, float) for value in summary["age"].values())


def test_single_value_has_zero_stdev(tmp_path: Path) -> None:
    summary = summarize(str(write(tmp_path, "x\n4\n")))
    assert summary["x"]["stdev"] == 0.0
    assert summary["x"]["median"] == 4.0


def test_mixed_and_empty_columns_are_skipped(tmp_path: Path) -> None:
    summary = summarize(str(write(tmp_path, "a,b,c\n1,x,\n2,3,\n")))
    assert list(summary) == ["a"]


def test_negative_and_decimal_values(tmp_path: Path) -> None:
    summary = summarize(str(write(tmp_path, "v\n-1.5\n2.5\n-3\n")))
    assert summary["v"]["min"] == -3.0
    assert summary["v"]["max"] == 2.5
    assert summary["v"]["median"] == -1.5


def test_summarize_errors(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        summarize(str(tmp_path / "missing.csv"))
    with pytest.raises(ValueError):
        summarize(str(write(tmp_path, "")))


def test_cli_output(tmp_path: Path) -> None:
    result = run(str(write(tmp_path, SAMPLE)))
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "age: count=3 mean=34.00 median=36.00 min=25.00 max=41.00 stdev=8.19\n"
        "score: count=4 mean=81.50 median=82.75 min=70.00 max=90.50 stdev=8.78\n"
    )


def test_cli_without_numeric_columns(tmp_path: Path) -> None:
    result = run(str(write(tmp_path, "name\nAda\n")))
    assert (result.returncode, result.stdout) == (0, "No numeric columns.\n")


def test_cli_missing_file(tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.csv")
    result = run(missing)
    assert result.returncode == 1
    assert result.stderr.strip() == f"Error: file not found: {missing}"


def test_cli_empty_file(tmp_path: Path) -> None:
    empty = str(write(tmp_path, ""))
    result = run(empty)
    assert result.returncode == 1
    assert result.stderr.strip() == f"Error: empty file: {empty}"
