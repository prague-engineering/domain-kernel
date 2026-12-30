"""Hold calibration, tutorial and installed consumers to the same approved order records."""

from __future__ import annotations

from hashlib import sha256
from typing import TYPE_CHECKING

from development.public_api.document_ledger import write_inputs
from tests.support.repository_root import REPOSITORY_ROOT

if TYPE_CHECKING:
    from pathlib import Path


_EVIDENCE = REPOSITORY_ROOT / "docs/evidence"
_MATRIX = _EVIDENCE / "dk1-023-document-matrix.md"


def test_original_order_inputs_match_the_qualification_ledger(tmp_path: Path) -> None:
    write_inputs(root=tmp_path)
    documents = sorted((tmp_path / "inputs").iterdir())
    assert [doc.name for doc in documents] == [
        "notes.md",
        "report.pdf",
        "rows.csv",
        "word.docx",
        "workbook.xlsx",
    ]
    ledger = _MATRIX.read_text(encoding="utf-8").splitlines()
    for doc in documents:
        data = doc.read_bytes()
        digest = sha256(data).hexdigest()
        assert f"| `{doc.name}` | {len(data):,} | `{digest}` |" in ledger


def test_both_downstream_handoffs_pin_the_full_matrix() -> None:
    digest = sha256(_MATRIX.read_bytes()).hexdigest()
    for issue in (93, 97):
        handoff = (_EVIDENCE / f"dk1-023/for-{issue}.md").read_text(encoding="utf-8")
        assert f"issues/{issue}" in handoff
        assert f"](../{_MATRIX.name})" in handoff
        assert digest in handoff
