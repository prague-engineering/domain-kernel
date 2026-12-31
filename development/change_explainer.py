"""Check the structure and length of a PR's opening change explainer."""

import re
import sys
from pathlib import Path
from typing import Final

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


def explainer(text: str) -> str:
    """Extract the first section only if it opens with the explainer heading."""
    opening = text.lstrip().partition("\n## ")[0]
    return opening if re.match(r"## Change explainer\b", opening) else ""


def words(text: str) -> list[str]:
    """Split Markdown at formatting symbols and discard punctuation-only tokens."""
    tokens = _SYMBOLS.sub(" ", text).split()
    return [token for token in tokens if any(char.isalnum() for char in token)]


def check(text: str) -> list[str]:
    """Report all missing headings, missing labels and length violations."""
    block = explainer(text)
    if not block:
        return ["Change explainer must be the first section"]

    lines = block.splitlines()
    failures = [f"Missing heading: {title}" for title in _REQUIRED if f"### {title}" not in lines]
    failures.extend(
        f"Missing label: {label}"
        for label in _LABELS
        if not any(line.startswith(f"**{label}:**") for line in lines)
    )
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
