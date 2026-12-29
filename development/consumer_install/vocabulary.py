"""Verify the offline tokenizer input before it enters any consumer workspace."""

from __future__ import annotations

import hashlib
import os
import sys
from http import HTTPStatus
from http.client import HTTPSConnection
from pathlib import Path

HOST = "openaipublic.blob.core.windows.net"
PATH = "/encodings/o200k_base.tiktoken"
SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
SIZE = 3_613_922


def download() -> bytes:
    """Fetch one bounded publisher response."""
    connection = HTTPSConnection(HOST, timeout=45)
    try:
        connection.request("GET", PATH)
        response = connection.getresponse()
        if response.status != HTTPStatus.OK:
            raise OSError("Unable to provision the offline o200k_base vocabulary")
        return response.read(SIZE + 1)
    finally:
        connection.close()


def _verified(*, path: Path | None) -> bytes:
    if path is None:
        data = download()
    else:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Provide a regular vocabulary file")
        with path.open("rb") as source:
            data = source.read(SIZE + 1)
    if len(data) != SIZE or hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Unexpected o200k_base vocabulary digest")
    return data


def prepare(*, path: Path) -> None:
    """Fetch once on a miss and verify restored files without contacting the publisher."""
    if path.is_symlink() or path.exists():
        _ = _verified(path=path)
        return
    data = _verified(path=None)
    with path.open("xb") as target:
        _ = target.write(data)


def provision_vocabulary(*, root: Path) -> Path:
    """Give each test environment its own copy using tiktoken's cache filename."""
    source = os.environ.get("DK_TEST_VOCABULARY")
    data = _verified(path=Path(source) if source is not None else None)
    cache = root / "vocabulary"
    cache.mkdir()
    key = hashlib.sha1(f"https://{HOST}{PATH}".encode(), usedforsecurity=False).hexdigest()
    _ = (cache / key).write_bytes(data)
    return cache


if __name__ == "__main__":
    prepare(path=Path(sys.argv[1]))
