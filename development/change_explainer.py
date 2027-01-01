"""Check the structure and length of a PR's opening change explainer."""

import re
import sys
from io import StringIO
from pathlib import Path
from typing import Final

from markdown_it import MarkdownIt

LIMIT: Final = 600
_REQUIRED: Final = (
    "The problem before",
    "Scenario: before vs after",
    "Key concepts",
    "How it works",
    "What it does NOT do",
    "What you can now rely on",
    "How it was checked",
    "Decisions made during the issue",
    "Decision needed from a maintainer",
)
_LABELS: Final = ("In one sentence", "Follow-ups")
_SYMBOLS: Final = re.compile(r"[#*_`|\[\](){}<>~\\/-]+")


def _opening(text: str) -> tuple[str, set[str], set[str]]:
    """Use top-level Markdown blocks for structure and raw source for the word limit."""
    lines = StringIO(text, newline=None).readlines()
    headings: set[str] = set()
    labels: set[str] = set()
    tokens = MarkdownIt().parse(text)
    if not tokens or tokens[0].type != "heading_open" or tokens[0].tag != "h2":
        return "", headings, labels

    start = tokens[0].map
    if start is None or not re.match(r"## Change explainer\b", lines[start[0]].lstrip()):
        return "", headings, labels

    for token in tokens[1:]:
        if token.level != 0 or token.map is None:
            continue
        index = token.map[0]
        line = lines[index].strip()
        if token.type == "heading_open":
            if token.tag == "h2":
                return "".join(lines[:index]), headings, labels
            if token.tag == "h3":
                headings.add(line)
        elif token.type == "paragraph_open":
            labels.update(label for label in _LABELS if line.startswith(f"**{label}:**"))
    return text, headings, labels


def explainer(text: str) -> str:
    """Return the raw opening explainer, including literal examples."""
    return _opening(text)[0]


def words(text: str) -> list[str]:
    """Split Markdown at formatting symbols and discard punctuation-only tokens."""
    tokens = _SYMBOLS.sub(" ", text).split()
    return [token for token in tokens if any(char.isalnum() for char in token)]


def check(text: str) -> list[str]:
    """Report all missing headings, missing labels and length violations."""
    block, headings, labels = _opening(text)
    if not block:
        return ["Change explainer must be the first section"]

    failures = [
        f"Missing heading: {title}" for title in _REQUIRED if f"### {title}" not in headings
    ]
    failures.extend(f"Missing label: {label}" for label in _LABELS if label not in labels)
    count = len(words(block))
    if count > LIMIT:
        failures.append(f"Explainer has {count} words (limit {LIMIT})")
    return failures


def main(argv: list[str]) -> int:
    """Check a UTF-8 description file or read the PR body from standard input."""
    if len(argv) > 1:
        _ = sys.stderr.write("Usage: python -m development.change_explainer [FILE]\n")
        return 2
    text = Path(argv[0]).read_text(encoding="utf-8") if argv else sys.stdin.read()
    if failures := check(text):
        _ = sys.stderr.write("\n".join(failures) + "\n")
        return 1
    _ = sys.stdout.write(f"Change explainer ok ({len(words(explainer(text)))} words)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
