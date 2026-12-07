"""Reference solution for the word frequency spec."""

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

WORD = re.compile(r"[^\W\d_]+")


def top_words(text: str, n: int = 10, min_length: int = 1) -> list[tuple[str, int]]:
    if n < 1 or min_length < 1:
        raise ValueError("n and min_length must be at least 1")
    counts = Counter(word.lower() for word in WORD.findall(text) if len(word) >= min_length)
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:n]


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="word_freq.py")
    parser.add_argument("file")
    parser.add_argument("--top", type=_positive, default=10)
    parser.add_argument("--min-length", type=_positive, default=1)
    args = parser.parse_args(argv)
    if args.file == "-":
        text = sys.stdin.read()
    else:
        path = Path(args.file)
        if not path.is_file():
            print(f"Error: file not found: {args.file}", file=sys.stderr)
            return 1
        text = path.read_text(encoding="utf-8")
    for word, count in top_words(text, args.top, args.min_length):
        print(f"{word} {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
