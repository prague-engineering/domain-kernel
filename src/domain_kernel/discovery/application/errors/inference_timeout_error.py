"""Report an inference call that exceeded its captured timeout."""

from __future__ import annotations

from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.shared.diagnostics.issue import Issue


class InferenceTimeoutError(InferenceError):
    """An inference request reached its deadline before returning a response."""

    def __init__(
        self, *, timeout_seconds: float | None, setting: str = "inference.call_timeout_seconds"
    ) -> None:
        """Retain the configured deadline for replay and diagnostics."""
        if timeout_seconds is None:
            setting = "gateway"
        self.setting: str = setting
        duration = "" if timeout_seconds is None else f" after {timeout_seconds:g} seconds"
        remedy = (
            "Check the gateway timeout with its operator."
            if setting == "gateway"
            else f"Check the gateway limit {setting} with its operator."
            if setting.startswith("gateway.")
            else f"For new work increase {setting} or set {setting.split('.')[-1]}=None in Python."
        )
        message = (
            f"The model request timed out{duration}. {remedy} "
            "Inspect recovery before repeating a possible send."
        )
        super().__init__(
            message=message,
            retryable=False,
            issue=Issue(code="provider_timeout", path=("response",), message=message),
        )
        self.timeout_seconds: float | None = timeout_seconds
