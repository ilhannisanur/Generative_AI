"""Hidden acceptance tests for the word frequency spec. Run from the workspace root."""

import subprocess
import sys
from pathlib import Path

import pytest
from word_freq import top_words

SCRIPT = Path.cwd() / "word_freq.py"
TEXT = "The cat and the hat. THE end, the END!\nA cat? A cat."


def run(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_counts_case_insensitively_and_sorts() -> None:
    assert top_words(TEXT) == [
        ("the", 4),
        ("cat", 3),
        ("a", 2),
        ("end", 2),
        ("and", 1),
        ("hat", 1),
    ]


def test_top_n_and_min_length() -> None:
    assert top_words(TEXT, n=2) == [("the", 4), ("cat", 3)]
    assert top_words(TEXT, min_length=4) == []
    assert top_words(TEXT, n=3, min_length=3) == [("the", 4), ("cat", 3), ("end", 2)]


def test_digits_and_punctuation_separate_words() -> None:
    assert top_words("abc123def don't x_y") == [
        ("abc", 1),
        ("def", 1),
        ("don", 1),
        ("t", 1),
        ("x", 1),
        ("y", 1),
    ]


def test_unicode_letters() -> None:
    assert top_words("Çay çay ÇAY şeker") == [("çay", 3), ("şeker", 1)]


def test_empty_text() -> None:
    assert top_words("123 ... !!!") == []


@pytest.mark.parametrize(("n", "min_length"), [(0, 1), (1, 0)])
def test_invalid_arguments(n: int, min_length: int) -> None:
    with pytest.raises(ValueError):
        top_words(TEXT, n=n, min_length=min_length)


def test_cli(tmp_path: Path) -> None:
    path = tmp_path / "text.txt"
    path.write_text(TEXT, encoding="utf-8")
    result = run(str(path), "--top", "3")
    assert result.returncode == 0, result.stderr
    assert result.stdout == "the 4\ncat 3\na 2\n"
    result = run(str(path), "--min-length", "4")
    assert (result.returncode, result.stdout) == (0, "")


def test_cli_default_top_is_ten(tmp_path: Path) -> None:
    path = tmp_path / "text.txt"
    path.write_text(" ".join(f"w{chr(97 + i)}" for i in range(15)), encoding="utf-8")
    assert len(run(str(path)).stdout.splitlines()) == 10


def test_cli_reads_stdin() -> None:
    result = run("-", "--top", "1", stdin="b a b")
    assert (result.returncode, result.stdout) == (0, "b 2\n")


def test_cli_missing_file(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope.txt")
    result = run(missing)
    assert result.returncode == 1
    assert result.stderr.strip() == f"Error: file not found: {missing}"


@pytest.mark.parametrize("option", ["--top", "--min-length"])
def test_cli_rejects_values_below_one(tmp_path: Path, option: str) -> None:
    path = tmp_path / "text.txt"
    path.write_text(TEXT, encoding="utf-8")
    result = run(str(path), option, "0")
    assert result.returncode == 2
    assert result.stderr
