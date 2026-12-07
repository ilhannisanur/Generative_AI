import { useMemo } from "react";

import type { FileEntry } from "../api/runs";

type Node = { name: string; path: string; type: FileEntry["type"]; children: Node[] };

/** Nests the server's flat list, which names every folder before what is inside it. */
function buildTree(entries: FileEntry[]): Node[] {
  const root: Node[] = [];
  const folders = new Map<string, Node[]>([["", root]]);
  for (const { path, type } of entries) {
    const slash = path.lastIndexOf("/");
    const node: Node = { name: path.slice(slash + 1), path, type, children: [] };
    folders.get(path.slice(0, Math.max(slash, 0)))?.push(node);
    if (type === "dir") folders.set(path, node.children);
  }
  for (const nodes of folders.values()) {
    nodes.sort((a, b) => a.type.localeCompare(b.type) || a.name.localeCompare(b.name));
  }
  return root;
}

type Choice = { selected: string | null; onSelect: (path: string) => void };

export function FileTree({ entries, ...choice }: { entries: FileEntry[] } & Choice) {
  const tree = useMemo(() => buildTree(entries), [entries]);
  return <Branch nodes={tree} {...choice} />;
}

function Branch({ nodes, ...choice }: { nodes: Node[] } & Choice) {
  return (
    <ul className="tree">
      {nodes.map((node) => (
        <li key={node.path}>
          {node.type === "dir" ? (
            <details open>
              <summary>{node.name}/</summary>
              <Branch nodes={node.children} {...choice} />
            </details>
          ) : (
            <button
              type="button"
              className="pick"
              aria-current={node.path === choice.selected}
              onClick={() => choice.onSelect(node.path)}
            >
              {node.name}
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}
