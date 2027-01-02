"""Verify that cache restores cannot bypass the CI input pins."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest
import yaml
from pydantic import BaseModel, TypeAdapter

from development.consumer_install import vocabulary
from development.consumer_install.matrix import PYTHONS, ROOT
from development.sdk_checks import GROUPS

if TYPE_CHECKING:
    from pathlib import Path


class _Matrix(BaseModel):
    python: tuple[str, ...]
    group: tuple[str, ...] = ()


class _Strategy(BaseModel):
    matrix: _Matrix


class _Job(BaseModel):
    needs: str | list[str] | None = None
    strategy: _Strategy | None = None
    steps: list[dict[str, object]]


class _Workflow(BaseModel):
    jobs: dict[str, _Job]


class _Allowlist(BaseModel):
    patterns_allowed: list[str]


def test_vocabulary_download_is_shared_but_consumers_get_verified_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = b"pinned vocabulary"
    cached = tmp_path / "input"
    monkeypatch.setattr(vocabulary, "SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(vocabulary, "SIZE", len(data))
    monkeypatch.setattr(vocabulary, "download", lambda: data)
    vocabulary.prepare(path=cached)
    monkeypatch.setattr(vocabulary, "download", lambda: pytest.fail("unexpected download"))
    vocabulary.prepare(path=cached)
    monkeypatch.setenv("DK_TEST_VOCABULARY", str(cached))

    cache = vocabulary.provision_vocabulary(root=tmp_path)
    staged = cache / "fb374d419588a4632f3f557e76b4b70aebbca790"
    assert staged.read_bytes() == data
    _ = staged.write_bytes(b"edited by consumer")
    assert cached.read_bytes() == data

    _ = cached.write_bytes(data.swapcase())
    with pytest.raises(ValueError, match="digest"):
        vocabulary.prepare(path=cached)
    with pytest.raises(ValueError, match="digest"):
        _ = vocabulary.provision_vocabulary(root=tmp_path)
    cached.unlink()
    with pytest.raises(FileNotFoundError):
        _ = vocabulary.provision_vocabulary(root=tmp_path)


def test_vocabulary_rejects_bad_downloads_and_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cached = tmp_path / "input"
    monkeypatch.setattr(vocabulary, "download", lambda: b"bad")
    with pytest.raises(ValueError, match="digest"):
        vocabulary.prepare(path=cached)
    assert not cached.exists()
    cached.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="regular"):
        vocabulary.prepare(path=cached)


def test_ci_caches_only_pinned_inputs() -> None:
    github = ROOT / ".github"
    workflow = _Workflow.model_validate(yaml.safe_load((github / "workflows/ci.yml").read_text()))
    policy = _Allowlist.model_validate_json((github / "allowed-actions.json").read_bytes())
    (pin,) = [entry for entry in policy.patterns_allowed if entry.startswith("actions/cache@")]
    expected = {
        ("candidate", "dist/o200k_base.tiktoken"): "development/consumer_install/vocabulary.py",
        ("notebook", "${{ runner.temp }}/tour-originals"): "ontology-acquisition.json",
        ("notebook", "${{ runner.temp }}/manufacturing"): "manufacturing-acquisition.json",
        ("notebook", "${{ runner.temp }}/robot-1.9.11.jar"): "env.ROBOT_SHA256",
    }
    downloads = {"document_cache", "sdk", "sdk_report", "locked", "notebook", "docs"}
    events = (
        "github.event_name == 'pull_request' || "
        "(github.event_name == 'push' && github.ref == 'refs/heads/main')"
    )
    readers = "(!matrix.group || matrix.group == 'integration' || matrix.group == 'discovery')"
    for job, spec in workflow.jobs.items():
        for step in spec.steps:
            if str(step.get("uses")).startswith("astral-sh/setup-uv@"):
                options = TypeAdapter(dict[str, object]).validate_python(step["with"])
                if job not in downloads:
                    assert options.get("enable-cache") is False, job
                    continue
                downloads.remove(job)
                writer = job == "document_cache"
                condition = events if writer else f"({events}) && {readers}"
                assert options == {
                    "version": "${{ env.UV_VERSION }}",
                    "python-version": "${{ matrix.python }}"
                    if writer
                    else "${{ matrix.python || '3.13' }}",
                    "enable-cache": "${{ " + condition + " }}",
                    "cache-dependency-glob": "uv.lock",
                    "cache-suffix": "documents-${{ env.UV_VERSION }}",
                    "prune-cache": False,
                    "save-cache": writer,
                }, job
            if str(step.get("uses")).startswith("actions/cache@"):
                assert step["uses"] == pin
                inputs = TypeAdapter(dict[str, str]).validate_python(step["with"])
                assert inputs.keys() == {"key", "path"}
                assert expected.pop((job, inputs["path"])) in inputs["key"]
    assert not expected
    assert not downloads
    warm = workflow.jobs["document_cache"].steps[-1]
    assert warm["if"] == f"({events}) && steps.uv.outputs.cache-hit != 'true'"
    assert (
        warm["run"]
        == "uv sync --locked --no-install-project --no-default-groups --no-build --extra documents"
    )
    assert workflow.jobs["notebook"].needs == workflow.jobs["docs"].needs == "document_cache"


def test_required_quality_checks_reject_any_incomplete_sdk_job() -> None:
    workflow = _Workflow.model_validate(
        yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    )
    jobs = workflow.jobs
    for name in ("document_cache", "sdk", "sdk_report", "locked", "quality"):
        strategy = jobs[name].strategy
        assert strategy is not None
        assert strategy.matrix.python == PYTHONS
        if name == "sdk":
            assert strategy.matrix.group == GROUPS

    assert jobs["sdk"].needs == jobs["locked"].needs == ["candidate", "document_cache"]
    assert jobs["sdk_report"].needs == "sdk"
    quality = jobs["quality"]
    needs = quality.needs
    assert isinstance(needs, list)
    assert set(needs) == {
        "candidate",
        "document_cache",
        "sdk",
        "sdk_report",
        "locked",
        "independent",
        "security",
    }
    gate = quality.steps[-1]
    assert gate["if"] == "always()"
    script = str(gate["run"])
    for dependency in needs:
        assert "test '${{ needs." + dependency + ".result }}' = success" in script


def test_unconditional_dependency_security() -> None:
    raw = (ROOT / ".github/workflows/ci.yml").read_text()
    jobs = _Workflow.model_validate(yaml.safe_load(raw)).jobs
    assert jobs["security"].steps[-1] == {
        "name": "Audit locked dependencies",
        "run": "uv audit --locked",
    }
    assert "DK_PR173_PILLOW" not in raw
    assert "security" in (jobs["quality"].needs or [])
    section = raw.split("\n  security:", 1)[1].split("\n  docs:", 1)[0]
    assert all(key not in section for key in ("permissions:", "outputs:", "if:", "GH_TOKEN"))
