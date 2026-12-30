"""Apply the same byte and stability checks to live files and managed originals."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.sources.domain.bounds import check_bound

if TYPE_CHECKING:
    from typing import BinaryIO


def read_original_file(*, source: BinaryIO, max_bytes: int) -> tuple[bytes, os.stat_result]:
    """Read from an already confined handle and retain its stable byte count and identity."""
    descriptor = source.fileno()
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode):
        raise SourceReadError(message="Supply a regular file in this reader.")
    check_bound(
        path="processing.max_source_bytes",
        observed=before.st_size,
        maximum=max_bytes,
        message="Select a smaller original file.",
    )
    # The actual extent controls allocation. One extra byte detects growth.
    content = source.read(before.st_size + 1)
    after = os.fstat(descriptor)
    check_bound(
        path="processing.max_source_bytes",
        observed=len(content),
        maximum=max_bytes,
        message="Select a smaller original file.",
    )
    if len(content) != before.st_size or (
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    ) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise StaleStateError(message="Inspect the selected file after the writer has finished.")
    return content, before
