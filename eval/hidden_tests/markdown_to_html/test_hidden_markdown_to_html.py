"""Hidden acceptance tests for the Markdown-to-HTML spec. Run from the workspace root."""

import pytest
from markdown_html import to_html


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("", ""),
        ("# Title", "<h1>Title</h1>"),
        ("### Third", "<h3>Third</h3>"),
        ("###### Six", "<h6>Six</h6>"),
        ("Hello world", "<p>Hello world</p>"),
        ("first line\n  second line", "<p>first line second line</p>"),
        ("one\n\ntwo", "<p>one</p>\n<p>two</p>"),
        ("- a\n- b\n* c", "<ul><li>a</li><li>b</li><li>c</li></ul>"),
        ("1. a\n2. b\n10. c", "<ol><li>a</li><li>b</li><li>c</li></ol>"),
        ("```\nx = 1\ny = 2\n```", "<pre><code>x = 1\ny = 2</code></pre>"),
        ("```python\nprint('hi')\n```", "<pre><code>print('hi')</code></pre>"),
        ("```\nopen", "<pre><code>open</code></pre>"),
    ],
)
def test_blocks(markdown: str, expected: str) -> None:
    assert to_html(markdown) == expected


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("**bold** text", "<p><strong>bold</strong> text</p>"),
        ("an *italic* word", "<p>an <em>italic</em> word</p>"),
        ("use `x < y` here", "<p>use <code>x &lt; y</code> here</p>"),
        ("`**not bold**`", "<p><code>**not bold**</code></p>"),
        ("[site](https://example.com)", '<p><a href="https://example.com">site</a></p>'),
        ("[**big** link](/a)", '<p><a href="/a"><strong>big</strong> link</a></p>'),
        ("**bold** and *it*", "<p><strong>bold</strong> and <em>it</em></p>"),
    ],
)
def test_inline(markdown: str, expected: str) -> None:
    assert to_html(markdown) == expected


def test_html_is_escaped() -> None:
    assert to_html("<script>alert(1)</script> & co") == (
        "<p>&lt;script&gt;alert(1)&lt;/script&gt; &amp; co</p>"
    )
    assert to_html("```\n<b>&</b>\n```") == "<pre><code>&lt;b&gt;&amp;&lt;/b&gt;</code></pre>"


def test_quotes_are_escaped_in_href() -> None:
    assert to_html('[x](/a"b)') == '<p><a href="/a&quot;b">x</a></p>'


def test_no_inline_formatting_in_code_blocks() -> None:
    assert to_html("```\n**x** [a](b)\n```") == "<pre><code>**x** [a](b)</code></pre>"


def test_inline_formatting_in_headings_and_list_items() -> None:
    assert to_html("## A *b*") == "<h2>A <em>b</em></h2>"
    assert to_html("- `c` item") == "<ul><li><code>c</code> item</li></ul>"


def test_block_lines_end_a_paragraph() -> None:
    assert to_html("text\n# Head\nmore") == "<p>text</p>\n<h1>Head</h1>\n<p>more</p>"
    assert to_html("text\n- item") == "<p>text</p>\n<ul><li>item</li></ul>"


def test_full_document() -> None:
    markdown = (
        "# Notes\n\nSome **important** text\nacross lines.\n\n"
        "- one\n- two\n\n1. first\n\n```\ncode <here>\n```\n\nEnd."
    )
    assert to_html(markdown) == (
        "<h1>Notes</h1>\n"
        "<p>Some <strong>important</strong> text across lines.</p>\n"
        "<ul><li>one</li><li>two</li></ul>\n"
        "<ol><li>first</li></ol>\n"
        "<pre><code>code &lt;here&gt;</code></pre>\n"
        "<p>End.</p>"
    )
