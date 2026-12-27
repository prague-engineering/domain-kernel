from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain_kernel import InferenceError
from domain_kernel.discovery.infrastructure.checkpoint.stage_checkpoints import StageCheckpoints


@given(
    st.binary(max_size=100).filter(
        lambda b: len(b) != sha256().digest_size * 2 or not all(c in b"0123456789abcdef" for c in b)
    )
)
def test_malformed_pointer_does_not_read_an_object(data: bytes) -> None:
    with TemporaryDirectory() as d:
        path = Path(d) / "saved"
        _ = path.write_bytes(data)
        with pytest.raises(InferenceError, match=r"pointer.*Restore"):
            _ = StageCheckpoints(directory=path.parent, key=path.name).load()
        assert path.read_bytes() == data


@pytest.mark.parametrize(
    ("payload", "reason"),
    [(None, "missing"), (b"damaged", "integrity"), (b'{"batches":[]}', "stage")],
)
def test_checkpoint_failures_are_distinct(
    tmp_path: Path, payload: bytes | None, reason: str
) -> None:
    digest = sha256(b'{"batches":[]}').hexdigest()
    _ = (tmp_path / "saved").write_text(digest)
    if payload is not None:
        (tmp_path / "objects").mkdir()
        _ = (tmp_path / "objects" / digest).write_bytes(payload)
    with pytest.raises(InferenceError, match=reason + ".*Restore") as caught:
        _ = StageCheckpoints(directory=tmp_path, key="saved").load()
    assert not caught.value.retryable


def test_unrelated_io_failure_is_not_reported_as_missing(tmp_path: Path) -> None:
    digest = "a" * 64
    _ = (tmp_path / "saved").write_text(digest)
    (tmp_path / "objects" / digest).mkdir(parents=True)
    with pytest.raises(IsADirectoryError):
        _ = StageCheckpoints(directory=tmp_path, key="saved").load()
