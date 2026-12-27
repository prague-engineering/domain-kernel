"""Reopen a captured staged request on an isolated, journal-free checkpoint copy."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

import domain_kernel as dk

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Never


def _blocked_prediction(_text: str, _labels: list[str]) -> Never:
    """Fail closed even if an executor incorrectly tries to invoke the detached predictor."""
    raise dk.InferenceError(
        message="Offline recovery cannot run the mention detector. Supply a completed checkpoint."
    )


class OfflineRecovery:
    """Recover one previously authorized, retained request without a provider fallback."""

    @staticmethod
    async def recover(
        *, gateway: dk.LangGraphDiscoveryGateway, directory: Path, request: dk.ModelRequest
    ) -> dk.ModelResponse:
        """Use a private checkpoint copy, without modifying the client's configuration."""
        if type(gateway) is not dk.LangGraphDiscoveryGateway or not gateway.retain_responses:
            raise dk.InferenceError(message="Supply the original retained staged configuration.")
        if request.provider_stage is not None:
            raise dk.InferenceError(message="Supply the original staged discovery request.")
        await asyncio.to_thread(
            OfflineRecovery._check_copy, directory=directory, original=gateway.directory
        )
        isolated = OfflineRecovery.isolate(gateway=gateway, directory=directory)
        OfflineRecovery.verify(original=gateway, isolated=isolated, directory=directory)
        return await isolated.generate(request=request)

    @staticmethod
    def isolate(
        *, gateway: dk.LangGraphDiscoveryGateway, directory: Path
    ) -> dk.LangGraphDiscoveryGateway:
        """Keep routing identity, including the decision mode before providers disappear."""
        active = gateway.decisions_active
        detector = gateway.mention_detector
        return replace(
            gateway,
            directory=directory,
            gateway=None,
            stage_routes={
                stage: dk.DiscoveryStageRoute(profile=route.profile, gateway=None)
                for stage, route in gateway.stage_routes.items()
            },
            decisions_enabled=active,
            mention_detector=(
                None
                if detector is None
                else dk.NamedEntityHints(
                    predict=_blocked_prediction,
                    profile=detector.profile,
                    labels=tuple(detector.labels),
                )
            ),
        )

    @staticmethod
    def verify(
        *,
        original: dk.LangGraphDiscoveryGateway,
        isolated: dk.LangGraphDiscoveryGateway,
        directory: Path,
    ) -> None:
        """Refuse before generation even if only one override or predictor is still active."""
        if type(isolated) is not dk.LangGraphDiscoveryGateway or isolated.gateway is not None:
            OfflineRecovery._active(route="primary provider")
        for stage, route in isolated.stage_routes.items():
            if route.gateway is not None:
                OfflineRecovery._active(route=f"{stage.name} provider")
        if isolated.decision_provider() is not None:
            OfflineRecovery._active(route="endpoint decision provider")
        detector = isolated.mention_detector
        if detector is not None and (
            type(detector) is not dk.NamedEntityHints or detector.predict is not _blocked_prediction
        ):
            OfflineRecovery._active(route="mention predictor")
        source = original.mention_detector
        before = None if source is None else (source.profile, tuple(source.labels))
        after = None if detector is None else (detector.profile, tuple(detector.labels))
        if (
            before != after
            or isolated.directory != directory
            or isolated.profile != original.profile
            or isolated.decisions_enabled is not original.decisions_active
            or isolated.decisions_active is not original.decisions_active
            or {s: r.profile for s, r in isolated.stage_routes.items()}
            != {s: r.profile for s, r in original.stage_routes.items()}
            or replace(
                isolated,
                directory=original.directory,
                gateway=original.gateway,
                stage_routes=original.stage_routes,
                mention_detector=source,
                decisions_enabled=original.decisions_enabled,
            )
            != original
        ):
            raise dk.InferenceError(
                message="Recovery identity changed. Supply the original request and configuration."
            )

    @staticmethod
    def _active(*, route: str) -> Never:
        raise dk.InferenceError(message=f"Active {route}. Disconnect it on the recovery copy.")

    @staticmethod
    def _check_copy(*, directory: Path, original: Path) -> None:
        if (
            directory.is_symlink()
            or not directory.is_dir()
            or directory.resolve() == original.resolve()
            or any(p.is_symlink() for p in directory.rglob("*"))
            or any(directory.glob("*.sqlite3*"))
        ):
            raise dk.InferenceError(
                message="Supply a separate private checkpoint copy without links or journals."
            )
