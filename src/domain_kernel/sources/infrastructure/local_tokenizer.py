"""Construct the pinned hybrid tokenizer without a network-capable cache loader."""

from __future__ import annotations

import os
from base64 import b64decode
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir
from typing import TYPE_CHECKING, final

from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError

if TYPE_CHECKING:
    from tiktoken import Encoding


# o200k_base vocabulary and splitting expression from tiktoken 0.14.
# MIT License
#
# Copyright (c) 2022 OpenAI, Shantanu Jain
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
_PATTERN = (
    r"[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+(?i:'s|'t|'re|'ve|'m|'ll|'d)?|"
    r"[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*(?i:'s|'t|'re|'ve|'m|'ll|'d)?|"
    r"\p{N}{1,3}|"
    r" ?[^\s\p{L}\p{N}]+[\r\n/]*|"
    r"\s*[\r\n]+|"
    r"\s+(?!\S)|"
    r"\s+"
)
_NAME = "fb374d419588a4632f3f557e76b4b70aebbca790"
_DIGEST = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
_MISSING = "Provision the pinned o200k_base vocabulary locally or select hierarchical chunking."


@final
class MissingVocabularyError(MissingCapabilityError):
    """Identify a missing local vocabulary without transferring paths or parser messages."""

    def __init__(self) -> None:
        """Suggest an offline recovery for the pinned component."""
        super().__init__(message=_MISSING)


def vocabulary_cache() -> str:
    """Resolve the host cache before worker scratch isolation and preserve opt-out."""
    configured = os.environ.get("TIKTOKEN_CACHE_DIR")
    return str(Path(gettempdir()) / "data-gym-cache") if configured is None else configured


def vocabulary(*, path: Path | None) -> bytes:
    """Verify local bytes at use and leave a missing or substituted cache untouched."""
    if path is None:
        cache = vocabulary_cache()
        if cache == "":
            raise MissingVocabularyError
        path = Path(cache) / _NAME
    try:
        if path.is_symlink() or not path.is_file():
            raise MissingVocabularyError
        with path.open("rb") as stream:
            data = stream.read(4 * 1024 * 1024)
    except OSError:
        raise MissingVocabularyError from None
    if sha256(data).hexdigest() != _DIGEST:
        raise MissingVocabularyError
    return data


def local_encoding(*, path: Path | None) -> Encoding:
    """Use the verified in-memory bytes, never a path that can change after validation."""
    from tiktoken import Encoding  # noqa: PLC0415

    ranks: dict[bytes, int] = {}
    for line in vocabulary(path=path).splitlines():
        token, rank = line.split()
        ranks[b64decode(token, validate=True)] = int(rank)
    return Encoding(
        name="o200k_base",
        pat_str=_PATTERN,
        mergeable_ranks=ranks,
        special_tokens={"<|endoftext|>": 199999, "<|endofprompt|>": 200018},
    )
