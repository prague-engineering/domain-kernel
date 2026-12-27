"""Dispatch outcomes that must never be treated as ordinary provider retries."""

from typing import ClassVar

from domain_kernel.discovery.application.errors.inference_error import InferenceError


class DispatchUncertainError(InferenceError):
    """A possible external effect requires reconciliation before a repeat."""

    _error_code: ClassVar[str] = "dispatch_uncertain"
