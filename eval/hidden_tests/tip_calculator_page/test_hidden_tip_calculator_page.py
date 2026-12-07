"""Hidden acceptance tests for the tip calculator page spec. Run from the workspace root.

The HTML is checked with Python's parser; tip.js runs in Node with a minimal stand-in
for `document` that offers only what the spec allows the page to use.
"""

import json
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path.cwd()
TIP_JS = ROOT / "tip.js"


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: list[tuple[str, dict[str, str | None]]] = []
        self.text: dict[str, str] = {}
        self._open: list[str] = []
        self.body_children: list[str] = []
        self._depth_in_body: int | None = None
        self.doctype = ""

    def handle_decl(self, decl: str) -> None:
        self.doctype = decl

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.append((tag, dict(attrs)))
        if self._depth_in_body is not None and len(self._open) == self._depth_in_body:
            self.body_children.append(tag)
        if tag == "body":
            self._depth_in_body = len(self._open) + 1
        if tag not in ("input", "meta", "link", "br", "img"):
            self._open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._open:
            while self._open and self._open.pop() != tag:
                pass

    def handle_data(self, data: str) -> None:
        if self._open:
            self.text[self._open[-1]] = self.text.get(self._open[-1], "") + data


@pytest.fixture(scope="module")
def page() -> PageParser:
    parser = PageParser()
    parser.feed((ROOT / "index.html").read_text(encoding="utf-8"))
    return parser


def by_id(page: PageParser, element_id: str) -> tuple[str, dict[str, str | None]]:
    matches = [(tag, attrs) for tag, attrs in page.elements if attrs.get("id") == element_id]
    assert len(matches) == 1, f"expected one element with id {element_id}"
    return matches[0]


def node(script: str, *args: str) -> str:
    result = subprocess.run(
        ["node", "-e", script, *args], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_html5_page_with_title_and_heading(page: PageParser) -> None:
    assert page.doctype.lower() == "doctype html"
    assert page.text.get("title", "").strip() == "Tip Calculator"
    assert page.text.get("h1", "").strip() == "Tip Calculator"


@pytest.mark.parametrize(
    ("element_id", "value"), [("bill", None), ("tip-percent", "15"), ("people", "1")]
)
def test_inputs_have_labels(page: PageParser, element_id: str, value: str | None) -> None:
    tag, attrs = by_id(page, element_id)
    assert (tag, attrs.get("type")) == ("input", "number")
    if value is not None:
        assert attrs.get("value") == value
    labels = [attrs for tag, attrs in page.elements if tag == "label"]
    assert any(label.get("for") == element_id for label in labels)


def test_button_outputs_and_script(page: PageParser) -> None:
    tag, attrs = by_id(page, "calculate")
    assert (tag, attrs.get("type")) == ("button", "button")
    assert by_id(page, "result")[0] == "p"
    assert by_id(page, "error")[0] == "p"
    scripts = [attrs for tag, attrs in page.elements if tag == "script"]
    assert [script.get("src") for script in scripts] == ["tip.js"]
    assert page.body_children[-1] == "script"


CALC = "const { calculateTip } = require(process.argv[1]);"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ("50, 15, 2", {"tip": 7.5, "total": 57.5, "perPerson": 28.75}),
        ("100, 20, 3", {"tip": 20, "total": 120, "perPerson": 40}),
        ("10, 15, 3", {"tip": 1.5, "total": 11.5, "perPerson": 3.83}),
        ("0, 0, 1", {"tip": 0, "total": 0, "perPerson": 0}),
        ("33.33, 18, 1", {"tip": 6, "total": 39.33, "perPerson": 39.33}),
    ],
)
def test_calculate_tip(args: str, expected: dict[str, float]) -> None:
    output = node(f"{CALC} console.log(JSON.stringify(calculateTip({args})));", str(TIP_JS))
    assert json.loads(output) == expected


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ("-1, 15, 1", "Bill must be a non-negative number"),
        ("NaN, 15, 1", "Bill must be a non-negative number"),
        ("10, -1, 1", "Tip percent must be between 0 and 100"),
        ("10, 101, 1", "Tip percent must be between 0 and 100"),
        ("10, 15, 0", "People must be a whole number of at least 1"),
        ("10, 15, 1.5", "People must be a whole number of at least 1"),
    ],
)
def test_calculate_tip_errors(args: str, message: str) -> None:
    script = (
        f"{CALC} try {{ calculateTip({args}); console.log('no error'); }}"
        " catch (e) { console.log(e instanceof Error ? e.message : 'not an Error'); }"
    )
    assert node(script, str(TIP_JS)).strip() == message


def test_format_money() -> None:
    script = (
        "const { formatMoney } = require(process.argv[1]);"
        "console.log([formatMoney(0), formatMoney(7.5), formatMoney(1234.5)].join(' '));"
    )
    assert node(script, str(TIP_JS)).strip() == "$0.00 $7.50 $1234.50"


DOM_SCRIPT = """
const handlers = {};
const elements = {};
for (const id of ["bill", "tip-percent", "people", "calculate", "result", "error"]) {
  elements[id] = {
    value: "",
    textContent: "stale",
    addEventListener(type, handler) { handlers[id + ":" + type] = handler; },
  };
}
global.document = { getElementById: (id) => elements[id] };
const [bill, tip, people] = JSON.parse(process.argv[2]);
elements["bill"].value = bill;
elements["tip-percent"].value = tip;
elements["people"].value = people;
require(process.argv[1]);
handlers["calculate:click"]();
console.log(JSON.stringify({
  result: elements["result"].textContent,
  error: elements["error"].textContent,
}));
"""


def click(bill: str, tip: str, people: str) -> dict[str, str]:
    output = node(DOM_SCRIPT, str(TIP_JS), json.dumps([bill, tip, people]))
    result: dict[str, str] = json.loads(output)
    return result


def test_click_shows_result() -> None:
    assert click("50", "15", "2") == {
        "result": "Tip: $7.50 | Total: $57.50 | Per person: $28.75",
        "error": "",
    }


def test_click_shows_error() -> None:
    assert click("50", "15", "0") == {
        "result": "",
        "error": "People must be a whole number of at least 1",
    }
