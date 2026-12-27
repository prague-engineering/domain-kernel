"""Cross-check the locked test tools separately from each pristine runtime."""

from __future__ import annotations

from functools import cache
from importlib.metadata import distribution
from typing import TYPE_CHECKING

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from pydantic import BaseModel

if TYPE_CHECKING:
    from development.consumer_install.inventory import Inventory
    from development.consumer_install.matrix import InstallationRow


@cache
def _metadata(name: str) -> tuple[str, tuple[Requirement, ...], frozenset[str]]:
    dist = distribution(name)
    roots: set[str] = set()
    for file in dist.files or ():
        top = file.parts[0]
        if len(file.parts) == 1 and file.suffix in {".py", ".so"}:
            roots.add(top.partition(".")[0])
        elif len(file.parts) > 1 and top.isidentifier() and top != "__pycache__":
            roots.add(top)
    return dist.version, tuple(Requirement(v) for v in dist.requires or ()), frozenset(roots)


class HarnessTools(BaseModel):
    """The added package versions and import roots unavailable to pristine integrations."""

    added: dict[str, str]
    protected: tuple[str, ...]

    @property
    def pins(self) -> list[str]:
        """Construct only exact host pins for the separate harness install."""
        return [f"{name}=={version}" for name, version in sorted(self.added.items())]

    @classmethod
    def expected(cls, *, row: InstallationRow, inventory: Inventory) -> HarnessTools:
        """Resolve only the locked harness edges absent from the installed graph."""
        names = ["pytest", "pytest-asyncio"] if row.tests else []
        if row.name == "combined":
            names.append("jsonschema")
        pins: dict[str, str] = {}
        roots: set[str] = set()
        runtime = inventory.indexed
        while names:
            name = canonicalize_name(names.pop())
            if name in runtime or name in pins:
                continue
            version, dependencies, imports = _metadata(name)
            pins[name] = version
            roots.update(imports)
            names.extend(
                req.name
                for req in dependencies
                if not req.marker or req.marker.evaluate(environment=inventory.markers())
            )
        return cls(added=pins, protected=tuple(sorted(roots)))
