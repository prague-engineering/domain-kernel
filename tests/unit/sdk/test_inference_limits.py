"""Public configuration and migration behavior of the three execution clocks."""

from pathlib import Path

import pytest

import domain_kernel as dk


def test_discovery_limits_distinguish_omission_and_disabled(tmp_path: Path) -> None:
    default_calls = 100
    defaults = dk.Client(config=dk.ClientConfiguration(base_dir=tmp_path)).inspect_configuration()
    assert defaults.limits.call_timeout.configured == 5 * 60
    assert defaults.limits.stage_timeout.configured == 10 * 60
    assert defaults.limits.run_timeout.configured == 40 * 60
    assert defaults.limits["inference.max_calls_per_run"].origin is dk.LimitOrigin.DEFAULT
    assert defaults.limits["inference.max_calls_per_run"].configured == default_calls
    disabled = dk.Client(
        config=dk.ClientConfiguration(
            base_dir=tmp_path,
            inference=dk.InferencePolicy(max_calls_per_run=None, call_timeout_seconds=None),
        )
    ).inspect_configuration()
    assert disabled.limits["inference.max_calls_per_run"].state is dk.LimitState.DISABLED
    assert disabled.limits.call_timeout.constraints[0].state is dk.LimitState.DISABLED
    assert disabled.limits["discovery.call_timeout"].effective == 10 * 60
    assert not list(tmp_path.iterdir())


def test_removed_clock_names_both_migrations(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"call_timeout_seconds.*run_timeout_seconds"):
        _ = dk.InferencePolicy.model_validate({"timeout_seconds": 950})
    path = tmp_path / "input.toml"
    _ = path.write_text("[inference]\ntimeout_seconds=950\nrun_timeout_seconds=950\n")
    with pytest.raises(dk.ConfigurationError, match=r"call_timeout_seconds.*run_timeout_seconds"):
        _ = dk.ClientConfiguration.from_toml(path=path)
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "name",
    [
        "max_calls_per_run",
        "max_attempts",
        "max_concurrent_calls",
        "max_output_bytes",
        "max_request_bytes",
        "max_input_bytes",
        "max_output_tokens",
    ],
)
@pytest.mark.parametrize("value", [0, -1, 1.5, True, "1"])
def test_invalid_integer_bounds(name: str, value: object) -> None:
    with pytest.raises(ValueError, match=name):
        _ = dk.InferencePolicy.model_validate({name: value})


@pytest.mark.parametrize("clock", ["call", "stage", "run"])
@pytest.mark.parametrize("value", [0, -1, True, "2", float("inf"), float("nan")])
def test_invalid_deadlines(clock: str, value: object) -> None:
    with pytest.raises(ValueError, match=clock):
        _ = dk.InferencePolicy.model_validate({f"{clock}_timeout_seconds": value})


@pytest.mark.parametrize("clock", ["call", "stage", "run"])
def test_removed_clock_cannot_coexist(tmp_path: Path, clock: str) -> None:
    with pytest.raises(ValueError, match=r"call_timeout_seconds.*run_timeout_seconds"):
        _ = dk.InferencePolicy.model_validate(
            {f"{clock}_timeout_seconds": 495, "timeout_seconds": 950}
        )
    path = tmp_path / "old.toml"
    _ = path.write_text(f"[inference]\ntimeout_seconds=950\n{clock}_timeout_seconds=495\n")
    with pytest.raises(dk.ConfigurationError, match=r"call_timeout_seconds.*run_timeout_seconds"):
        _ = dk.ClientConfiguration.from_toml(path=path)
    assert list(tmp_path.iterdir()) == [path]
