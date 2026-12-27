"""Dispatch outcomes that must never be treated as ordinary provider retries."""

from typing import ClassVar

from domain_kernel.discovery.application.errors.inference_error import InferenceError


class ReplayUnavailableError(InferenceError):
    """The exact journal entry cannot be served with current permission."""

    _error_code: ClassVar[str] = "replay_unavailable"
