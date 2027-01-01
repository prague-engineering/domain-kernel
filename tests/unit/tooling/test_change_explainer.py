"""Verify the PR opening, including the templates contributors copy."""

import sys
from io import StringIO

import pytest

from development.change_explainer import check, main, words
from tests.support.repository_root import REPOSITORY_ROOT

_SKILL = REPOSITORY_ROOT / ".agents/skills/software-factory/assets/change-explainer.md"
_GITHUB = REPOSITORY_ROOT / ".github/pull_request_template.md"
_EXAMPLE = REPOSITORY_ROOT / "docs/factory-explainer-example.md"


@pytest.fixture
def template() -> str:
    return _SKILL.read_text(encoding="utf-8")


def test_pr_templates_open_with_the_same_explainer(template: str) -> None:
    github = _GITHUB.read_text(encoding="utf-8")

    assert template.startswith("## Change explainer — <DK-ID> · PR #<n>")
    assert github.startswith(template)
    assert check(template) == []
    assert check(github) == []


def test_decision_heading_must_identify_a_maintainer(template: str) -> None:
    body = template.replace("### Decision needed from a maintainer", "### Decision needed")

    assert check(body) == ["Missing heading: Decision needed from a maintainer"]


def test_example_labels_the_copyable_section() -> None:
    document = _EXAMPLE.read_text(encoding="utf-8")
    start = document.index("## Change explainer")

    assert "example only" in document[:start].lower()
    assert check(document[start:]) == []


def test_explainer_must_open_the_description(template: str) -> None:
    assert check("Intro\n" + template) == ["Change explainer must be the first section"]
    assert check("\n" + template) == []


def test_where_this_fits_is_optional_for_standalone_work(template: str) -> None:
    start = template.index("### Where this fits")
    end = template.index("### The problem before")

    assert check(template[:start] + template[end:]) == []


def test_only_the_opening_section_can_supply_headings_and_labels(template: str) -> None:
    body = template.replace("### How it works", "#### How it works")
    body = body.replace("**In one sentence:**", "In one sentence")
    body = body.replace("**Follow-ups:**", "Follow-ups")
    body += "\n## Frozen contract\n### How it works\n**In one sentence:** OK\n**Follow-ups:** None"

    assert check(body) == [
        "Missing heading: How it works",
        "Missing label: In one sentence",
        "Missing label: Follow-ups",
    ]


def test_markdown_symbols_do_not_count_as_words() -> None:
    assert words("## Title\n\n**Bold** `code` | cell |") == ["Title", "Bold", "code", "cell"]


def test_limit_includes_600_words_and_excludes_later_sections(template: str) -> None:
    full = template + " word" * (600 - len(words(template)))

    assert check(full + "\n## Checks\n" + " result" * 601) == []
    assert check(full + " extra") == ["Explainer has 601 words (limit 600)"]


def test_command_reports_word_count_from_a_file(
    template: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(_SKILL)]) == 0
    assert capsys.readouterr().out == f"Change explainer ok ({len(words(template))} words)\n"


def test_command_rejects_invalid_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", StringIO("## Status\n"))

    assert main([]) == 1
    assert "must be the first section" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("opening", "closing"),
    [("```markdown", "```"), ("~~~~", "~~~~"), ("<!--", "-->")],
)
def test_literal_heading_does_not_end_the_explainer(
    template: str, opening: str, closing: str
) -> None:
    body = f"{template}\n{opening}\n## Sample\n{closing}\n"
    body += "word " * (601 - len(words(body)))

    assert check(body + "\n## Checks\nMore evidence") == ["Explainer has 601 words (limit 600)"]


@pytest.mark.parametrize(("opening", "closing"), [("<!--", "-->"), ("```", "```"), ("~~~", "~~~")])
def test_hidden_content_cannot_supply_required_structure(
    template: str, opening: str, closing: str
) -> None:
    body = template.replace("### How it works", f"{opening}\n### How it works\n{closing}")
    body = body.replace("**Follow-ups:**", f"{opening}\n**Follow-ups:**\n{closing}\n")

    assert check(body) == ["Missing heading: How it works", "Missing label: Follow-ups"]
