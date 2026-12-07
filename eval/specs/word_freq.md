# Word frequency CLI

## Idea

A command line tool that reads a text file and shows the most frequent words with their counts. I want to choose how many words it shows and skip short words like "a" or "of".

## Constraints

- Python 3.12, standard library only.
- A module `word_freq.py` at the workspace root.
- A word is a maximal run of letters (characters for which `str.isalpha()` is true). Words are compared case-insensitively and reported in lowercase. Digits, punctuation and whitespace separate words.
- `top_words(text: str, n: int = 10, min_length: int = 1) -> list[tuple[str, int]]` returns up to `n` pairs of `(word, count)`, ignoring words shorter than `min_length` letters. They are sorted by count, highest first, and words with the same count alphabetically. `n` or `min_length` below 1 raises `ValueError`.
- `python word_freq.py <file> [--top N] [--min-length M]` prints one line `<word> <count>` per pair from `top_words`, with `N` defaulting to 10 and `M` to 1. A file name of `-` reads standard input. Text with no words prints nothing. It exits with code 0.
- The file is read as UTF-8. A file that does not exist makes the CLI print `Error: file not found: <file>` to stderr and exit with code 1. `--top` or `--min-length` below 1 exits with code 2 and a message on stderr.
