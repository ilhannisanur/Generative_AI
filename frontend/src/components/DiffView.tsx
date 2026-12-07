import { useMemo } from "react";

import { type DiffFile, parseDiff } from "../run/diff";

const CHANGES: Record<DiffFile["change"], string> = {
  added: "New file",
  deleted: "Deleted",
  renamed: "Renamed",
  changed: "Changed",
};

const SIGNS = { add: "+", remove: "−", same: "", place: "" };

export function DiffView({ diff }: { diff: string }) {
  const files = useMemo(() => parseDiff(diff), [diff]);

  if (files.length === 0) return <p className="viewer-message">This step changed no files.</p>;
  return files.map((file, index) => (
    <section key={index} className="diff-file">
      <h4>
        {file.path ?? "Later changes"}
        {file.path !== null && (
          <span>
            {CHANGES[file.change]}
            {file.from !== null && ` from ${file.from}`}
          </span>
        )}
      </h4>
      {file.binary ? (
        <p className="viewer-message">This is not a text file, so its changes can't be shown.</p>
      ) : file.lines.length === 0 ? (
        <p className="viewer-message">No lines changed.</p>
      ) : (
        <div className="diff-scroll" tabIndex={0}>
          <table className="diff-lines">
            <tbody>
              {file.lines.map((line, row) => (
                <tr key={row} className={`diff-${line.kind}`}>
                  <td className="diff-number">{line.oldNumber}</td>
                  <td className="diff-number">{line.newNumber}</td>
                  <td className="diff-sign">{SIGNS[line.kind]}</td>
                  <td className="diff-text">{line.text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  ));
}
