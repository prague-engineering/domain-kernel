"""Dispatch outcomes that must never be treated as ordinary provider retries."""

from typing import ClassVar

from domain_kernel.discovery.application.errors.inference_error import InferenceError


class DispatchDeniedError(InferenceError):
    """A pre-dispatch failure. No protected bytes have been released."""

    _error_code: ClassVar[str] = "dispatch_denied"
