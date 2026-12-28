"""Verify that cache restores cannot bypass the CI input pins."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest
import yaml
from pydantic import BaseModel, TypeAdapter

from development.consumer_install import vocabulary
from development.consumer_install.matrix import ROOT

if TYPE_CHECKING:
    from pathlib import Path


class _Job(BaseModel):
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
    for job, spec in workflow.jobs.items():
        for step in spec.steps:
            if str(step.get("uses")).startswith("astral-sh/setup-uv@"):
                options = TypeAdapter(dict[str, object]).validate_python(step["with"])
                assert options.get("enable-cache") is False, job
            if str(step.get("uses")).startswith("actions/cache@"):
                assert step["uses"] == pin
                inputs = TypeAdapter(dict[str, str]).validate_python(step["with"])
                assert inputs.keys() == {"key", "path"}
                assert expected.pop((job, inputs["path"])) in inputs["key"]
    assert not expected
