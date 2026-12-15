/** The code editor, set up for reading. It is large, so only import this file dynamically. */

import "monaco-editor/basic-languages/monaco.contribution";
import "monaco-editor/features/bracketMatching/register";
import "monaco-editor/features/clipboard/register";
import "monaco-editor/features/find/register";
import "monaco-editor/features/folding/register";

import * as monaco from "monaco-editor/editor/editor.api";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";

self.MonacoEnvironment = { getWorker: () => new EditorWorker() };

/** A light theme in the colours of the page. Every token colour is at least 4.5:1 on white. */
monaco.editor.defineTheme("devteam", {
  base: "vs",
  inherit: true,
  rules: [
    { token: "", foreground: "0e1e24" },
    { token: "keyword", foreground: "0b5d66", fontStyle: "bold" },
    { token: "string", foreground: "1f7a55" },
    { token: "number", foreground: "8a4b14" },
    { token: "regexp", foreground: "8a4b14" },
    { token: "comment", foreground: "5f6f73", fontStyle: "italic" },
    { token: "type", foreground: "2f68b0" },
    { token: "type.identifier", foreground: "2f68b0" },
    { token: "delimiter", foreground: "4f5f64" },
    { token: "tag", foreground: "0b5d66" },
    { token: "attribute.name", foreground: "2f68b0" },
    { token: "attribute.value", foreground: "1f7a55" },
  ],
  colors: {
    "editor.background": "#ffffff",
    "editor.foreground": "#0e1e24",
    "editorLineNumber.foreground": "#5f6f73",
    "editorLineNumber.activeForeground": "#0b5d66",
    "editor.lineHighlightBackground": "#f3f6f6",
    "editor.lineHighlightBorder": "#f3f6f6",
    "editor.selectionBackground": "#c7e0e3",
    "editor.inactiveSelectionBackground": "#dbe9eb",
    "editorCursor.foreground": "#0b5d66",
    "editorIndentGuide.background1": "#e3eaeb",
    "editorIndentGuide.activeBackground1": "#b5c3c5",
    "editorGutter.background": "#f8fafa",
    focusBorder: "#0b5d66",
  },
});

export { monaco };
