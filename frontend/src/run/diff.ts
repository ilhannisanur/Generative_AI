/** Reads the text `git show` prints for one step. */

export type DiffLine = {
  kind: "add" | "remove" | "same" | "place";
  oldNumber: number | null;
  newNumber: number | null;
  text: string;
};

export type DiffFile = {
  /** Null for changes after a cut, where the file's name was left out. */
  path: string | null;
  change: "added" | "deleted" | "renamed" | "changed";
  /** The old name of a renamed file. */
  from: string | null;
  binary: boolean;
  lines: DiffLine[];
};

// Written by the server where it cut a long diff in the middle.
const CUT = /^\[\.\.\. \d+ bytes omitted \.\.\.\]$/;
const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$/;

const ESCAPES: Record<string, number> = { t: 9, n: 10, r: 13, '"': 34, "\\": 92 };

/** Git quotes names with unusual characters and writes their bytes as octal escapes. */
function unquote(raw: string): string {
  const text = raw.replace(/\t$/, "");
  if (!text.startsWith('"')) return text;
  const bytes: number[] = [];
  for (const [, octal, escaped, plain] of text
    .slice(1, -1)
    .matchAll(/\\([0-7]{3})|\\(.)|([^\\]+)/g)) {
    if (octal) bytes.push(parseInt(octal, 8));
    else if (escaped) bytes.push(ESCAPES[escaped] ?? escaped.charCodeAt(0));
    else bytes.push(...new TextEncoder().encode(plain));
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}

export function parseDiff(diff: string): DiffFile[] {
  const files: DiffFile[] = [];
  let file: DiffFile | undefined;
  // Line numbers are known only inside a hunk.
  let numbers: { old: number; new: number } | null = null;
  let afterCut = false;
  const lines = diff.replace(/\n$/, "").split("\n");

  function start(path: string | null): DiffFile {
    const next: DiffFile = { path, change: "changed", from: null, binary: false, lines: [] };
    files.push(next);
    numbers = null;
    return next;
  }

  for (let index = 0; index < lines.length; index++) {
    const line = lines[index] ?? "";
    if (CUT.test(line)) {
      file = start(null);
      afterCut = true;
      // What follows the cut usually starts in the middle of a line.
      index++;
      continue;
    }
    if (line.startsWith("diff --git ")) {
      const second = line.search(/ "?b\//);
      file = start(unquote(line.slice(second + 1)).slice(2));
      afterCut = false;
      continue;
    }
    if (!file) continue;

    const hunk = HUNK.exec(line);
    if (hunk) {
      numbers = { old: Number(hunk[1]), new: Number(hunk[2]) };
      // A deleted file has no line in the new version, so its old line is named.
      const start = numbers.new || numbers.old;
      const text = hunk[3] ? `Line ${start}: ${hunk[3]}` : `Line ${start}`;
      file.lines.push({ kind: "place", oldNumber: null, newNumber: null, text });
    } else if (numbers || afterCut) {
      const sign = line[0];
      if (sign === "\\") continue; // "No newline at end of file"
      const kind = sign === "+" ? "add" : sign === "-" ? "remove" : "same";
      file.lines.push({
        kind,
        oldNumber: numbers && kind !== "add" ? numbers.old++ : null,
        newNumber: numbers && kind !== "remove" ? numbers.new++ : null,
        text: line.slice(1),
      });
    } else if (line.startsWith("new file mode")) {
      file.change = "added";
    } else if (line.startsWith("deleted file mode")) {
      file.change = "deleted";
    } else if (line.startsWith("rename from ")) {
      file.change = "renamed";
      file.from = unquote(line.slice("rename from ".length));
    } else if (line.startsWith("Binary files ")) {
      file.binary = true;
    }
  }
  return files.filter((item) => item.path !== null || item.lines.length > 0);
}
