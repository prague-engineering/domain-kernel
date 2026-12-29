"""Check the admission order and the two public series without a private bundle."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from benchmarks.diagnostics.archive import MINIATURE, Manifest, Scorecard, miniature, verified


def test_unavailable_or_unapproved_archive(tmp_path: Path) -> None:
    root = tmp_path / "absent"
    assert verified(root, manifest=MINIATURE, authorized_digest=MINIATURE.digest()) is None
    with patch.object(Path, "lstat", side_effect=AssertionError):
        assert verified(root, manifest=MINIATURE, authorized_digest=None) is None
        with pytest.raises(ValueError, match="manifest"):
            _ = verified(root, manifest=MINIATURE, authorized_digest="a" * 64)
    with pytest.raises(ValueError, match="manifest"):
        _ = Manifest(reader=MINIATURE.reader, files=MINIATURE.files * 2)


@pytest.mark.parametrize(
    "damage", ["rename", "remove", "extra", "mode", "directory", "link", "alias"]
)
def test_entire_inventory_checked_before_first_payload(tmp_path: Path, damage: str) -> None:
    root = tmp_path / "archive"
    miniature(root)
    last = root / "invoice.json"
    match damage:
        case "rename":
            _ = last.rename(root / "different")
        case "remove":
            last.unlink()
        case "extra":
            (root / "extra").touch()
        case "mode":
            last.chmod(0o640)
        case "directory":
            root.chmod(0o750)
        case "link":
            last.unlink()
            last.symlink_to(root / "estimate.json")
        case "alias":
            (tmp_path / "alias").hardlink_to(last)
        case _:
            pytest.fail("unexpected mutation")
    with (
        patch.object(os, "open", side_effect=AssertionError),
        pytest.raises(ValueError, match=r"Unsafe|inventory"),
    ):
        _ = verified(root, manifest=MINIATURE, authorized_digest=MINIATURE.digest())


def test_changed_bytes_and_replacement_are_refused(tmp_path: Path) -> None:
    root = tmp_path / "archive"
    miniature(root)
    valid = verified(root, manifest=MINIATURE, authorized_digest=MINIATURE.digest())
    assert valid is not None
    assert valid.payloads() == tuple((root / entry.name).read_bytes() for entry in MINIATURE.files)
    last = root / "invoice.json"
    replacement = tmp_path / "copy"
    _ = replacement.write_bytes(last.read_bytes())
    replacement.chmod(0o600)
    _ = replacement.replace(last)
    with pytest.raises(ValueError, match="Changed"):
        _ = valid.payloads()
    _ = last.write_bytes(b"x" * MINIATURE.files[-1].size)
    with pytest.raises(ValueError, match="digest"):
        _ = verified(root, manifest=MINIATURE, authorized_digest=MINIATURE.digest())


def test_separate_series_without_offline_recovery(tmp_path: Path) -> None:
    path = Path("docs/evidence/discovery-v23-scorecard.json")
    score = Scorecard.read(path)
    original, fix = score.runs.values()
    rendered = score.model_dump_json()
    case = next(iter(original.cases.values()))
    for mapping in (
        score.runs,
        score.recipe,
        original.cases,
        case.calls,
        case.exact,
        case.final.fixtures,
    ):
        assert not hasattr(mapping, "clear")
        assert not hasattr(mapping, "__setitem__")
    assert Scorecard.model_validate_json(rendered) == score
    assert score.model_dump_json() == rendered
    assert tuple(len(c.initial.matched) for c in original.cases.values()) == (
        7,
        6,
        5,
        4,
        4,
        3,
        3,
        2,
        3,
        3,
        4,
        2,
    )
    assert tuple(fix.cases) == ("maintenance-docx-a", "maintenance-xlsx-a", "transit-multi-a")
    assert tuple(len(c.final.matched) for c in fix.cases.values()) == (4, 3, 3)
    assert (
        original.reviews_finished,
        original.required_meanings,
        original.pdf_checks,
        original.provider_calls,
        original.metered_tokens,
    ) == (3, (46, 60), (5, 17), 27, 891632)
    assert (
        fix.reviews_finished,
        fix.required_meanings,
        fix.pdf_checks,
        fix.provider_calls,
        fix.metered_tokens,
    ) == (3, (10, 10), None, 6, 86787)
    changed = tmp_path / "changed"
    _ = changed.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="reference"):
        _ = Scorecard.read(changed)
