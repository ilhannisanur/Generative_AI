"""Reference solution for the Markdown-to-HTML spec."""

import html
import re

HEADING = re.compile(r"(#{1,6}) (.*)")
BULLET = re.compile(r"[-*] (.*)")
NUMBERED = re.compile(r"\d+\. (.*)")
FENCE_OPEN = re.compile(r"```[^`\s]*")
CODE_SPAN = re.compile(r"`([^`]+)`")
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"\*(.+?)\*")


def _emphasis(text: str) -> str:
    escaped = html.escape(text, quote=False)
    return ITALIC.sub(r"<em>\1</em>", BOLD.sub(r"<strong>\1</strong>", escaped))


def _links(text: str) -> str:
    parts: list[str] = []
    position = 0
    for match in LINK.finditer(text):
        parts.append(_emphasis(text[position : match.start()]))
        href = html.escape(match.group(2), quote=True).replace("&#x27;", "'")
        parts.append(f'<a href="{href}">{_emphasis(match.group(1))}</a>')
        position = match.end()
    parts.append(_emphasis(text[position:]))
    return "".join(parts)


def inline(text: str) -> str:
    parts: list[str] = []
    position = 0
    for match in CODE_SPAN.finditer(text):
        parts.append(_links(text[position : match.start()]))
        parts.append(f"<code>{html.escape(match.group(1), quote=False)}</code>")
        position = match.end()
    parts.append(_links(text[position:]))
    return "".join(parts)


def _is_block_start(line: str) -> bool:
    return bool(
        HEADING.fullmatch(line)
        or BULLET.fullmatch(line)
        or NUMBERED.fullmatch(line)
        or FENCE_OPEN.fullmatch(line.rstrip())
    )


def to_html(markdown: str) -> str:
    lines = markdown.split("\n")
    blocks: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
        elif FENCE_OPEN.fullmatch(line.rstrip()):
            index += 1
            code: list[str] = []
            while index < len(lines) and lines[index].rstrip() != "```":
                code.append(lines[index])
                index += 1
            index += 1  # the closing fence, if any
            blocks.append(f"<pre><code>{html.escape(chr(10).join(code), quote=False)}</code></pre>")
        elif heading := HEADING.fullmatch(line):
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{inline(heading.group(2).strip())}</h{level}>")
            index += 1
        elif BULLET.fullmatch(line) or NUMBERED.fullmatch(line):
            pattern, tag = (BULLET, "ul") if BULLET.fullmatch(line) else (NUMBERED, "ol")
            items: list[str] = []
            while index < len(lines) and (item := pattern.fullmatch(lines[index])):
                items.append(f"<li>{inline(item.group(1).strip())}</li>")
                index += 1
            blocks.append(f"<{tag}>{''.join(items)}</{tag}>")
        else:
            paragraph: list[str] = []
            while index < len(lines) and lines[index].strip() and not _is_block_start(lines[index]):
                paragraph.append(lines[index].strip())
                index += 1
            blocks.append(f"<p>{inline(' '.join(paragraph))}</p>")
    return "\n".join(blocks)
