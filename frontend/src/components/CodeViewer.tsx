import { useEffect, useRef, useState } from "react";

import { Skeleton } from "./Skeleton";

type Monaco = typeof import("../run/monaco").monaco;

/** Monaco takes the language from the file name. It has no plain JSON highlighting without a
 * language service, and the JavaScript highlighting reads JSON well. */
function languageFor(path: string): string | undefined {
  return path.endsWith(".json") ? "javascript" : undefined;
}

export function CodeViewer({ path, content }: { path: string; content: string }) {
  const [monaco, setMonaco] = useState<Monaco | null>(null);
  const [failed, setFailed] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const editor = useRef<ReturnType<Monaco["editor"]["create"]>>(null);

  useEffect(() => {
    import("../run/monaco").then(
      (loaded) => setMonaco(() => loaded.monaco),
      (error: unknown) => {
        console.error(error);
        setFailed(true);
      },
    );
  }, []);

  useEffect(() => {
    if (!monaco || !container.current) return;
    const model = monaco.editor.createModel("", languageFor(path), monaco.Uri.file(path));
    const created = monaco.editor.create(container.current, {
      model,
      theme: "devteam",
      readOnly: true,
      domReadOnly: true,
      ariaLabel: `Contents of ${path}`,
      // Tab leaves the viewer instead of being typed into it.
      tabFocusMode: true,
      automaticLayout: true,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      fontFamily: '"JetBrains Mono Variable", ui-monospace, monospace',
      fontSize: 13,
    });
    editor.current = created;
    // The web font may arrive after the editor measured the fallback font.
    void document.fonts.ready.then(() => monaco.editor.remeasureFonts());
    return () => {
      editor.current = null;
      created.dispose();
      model.dispose();
    };
  }, [monaco, path]);

  // A newer version of the same file keeps the reader's place.
  useEffect(() => {
    const current = editor.current;
    if (!current || current.getValue() === content) return;
    const place = current.saveViewState();
    current.setValue(content);
    current.restoreViewState(place);
  }, [monaco, path, content]);

  if (failed) {
    return <p className="viewer-message">The code viewer couldn't load. Reload the page.</p>;
  }
  if (!monaco) return <Skeleton label="Opening the file…" lines={6} className="skeleton-code" />;
  return <div ref={container} className="code-viewer" />;
}
