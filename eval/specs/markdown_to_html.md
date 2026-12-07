# Markdown-to-HTML converter

## Idea

A small Markdown to HTML converter library for a subset of Markdown: headings, paragraphs, bullet and numbered lists, fenced code blocks, and inline bold, italic, code and links. It should escape HTML so the output is safe to put in a page.

## Constraints

- Python 3.12, standard library only.
- A module `markdown_html.py` at the workspace root with one function `to_html(markdown: str) -> str`.
- The input is split into blocks. Blank lines (empty or whitespace only) separate blocks and produce no output.
  - A heading is a line of 1 to 6 `#` characters, a space, and text: `# Title` becomes `<h1>Title</h1>`, up to `<h6>`.
  - A bullet list is one or more consecutive lines starting with `- ` or `* `: `<ul><li>one</li><li>two</li></ul>`.
  - A numbered list is one or more consecutive lines starting with digits, a dot and a space (`1. `): `<ol><li>one</li><li>two</li></ol>`.
  - A fenced code block starts with a line that is exactly three backticks (optionally followed by a language name, which is ignored) and ends at the next line that is exactly three backticks. Its lines are joined with `\n` and wrapped as `<pre><code>...</code></pre>`. Inside a code block, only HTML escaping applies, no inline formatting. An unclosed block runs to the end of the input.
  - Any other run of consecutive lines is a paragraph. Its lines are stripped and joined with a single space: `<p>...</p>`. A heading, list item or code fence line ends the paragraph before it.
- Blocks in the output are joined with `\n`. The output has no trailing newline; empty input gives an empty string.
- Inline formatting in headings, list items and paragraphs, applied in this order:
  1. `` `code` `` becomes `<code>code</code>`; its content is escaped and gets no further formatting.
  2. `[text](url)` becomes `<a href="url">text</a>`; inline formatting still applies to the text.
  3. `**bold**` becomes `<strong>bold</strong>`.
  4. `*italic*` becomes `<em>italic</em>`.
- Text is HTML-escaped: `&` → `&amp;`, `<` → `&lt;`, `>` → `&gt;`. Inside the `href` attribute, `"` is also escaped as `&quot;`.
