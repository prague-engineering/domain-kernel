"""Observe the temporary environment and child processes via a private site hook."""

from __future__ import annotations

import atexit
import builtins
import hashlib
import importlib
import inspect
import os
import sys
from importlib.machinery import PathFinder
from pathlib import Path
from types import CodeType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from importlib.machinery import ModuleSpec
    from types import ModuleType


def process_tag(arguments: Sequence[str], *, site: Path) -> str:
    """Identify a Python invocation without retaining private paths or script bodies."""
    if arguments[:2] == ["-I", "-c"]:
        parts = ["inline"]
    elif "tests.support.discovery.resume" in arguments:
        parts = ["resume"]
    else:
        parts = [Path(arg).name if arg.endswith(".py") else arg for arg in arguments]
    return hashlib.sha256("\0".join([str(site), *parts]).encode()).hexdigest()


def _record(event: str) -> None:
    _ = os.write(_events, (event + "\n").encode())


def _block(event: str) -> None:
    _record("forbidden " + event)
    raise RuntimeError(event)


def _require_runtime(name: str, caller: str | None) -> None:
    # LinkML can supply pytest itself. Its one explicitly enabled harness
    # plugin is loaded by the runner, never by the installed SDK.
    if (caller, name) == ("_pytest.config", "pytest_asyncio.plugin"):
        return
    if name.partition(".")[0] in _harness and caller and caller.partition(".")[0] in _runtime:
        _block("harness import " + name + " by " + caller)


def _saved_import() -> Callable[
    [str, dict[str, object] | None, dict[str, object] | None, Sequence[str], int], object
]:
    return builtins.__import__


def _guard_import(
    name: str,
    globals: dict[str, object] | None = None,  # noqa: A002 - built-in keyword
    locals: dict[str, object] | None = None,  # noqa: A002 - built-in keyword
    fromlist: Sequence[str] = (),
    level: int = 0,
) -> object:
    caller = globals.get("__name__") if globals else None
    if not level and isinstance(caller, str):
        _require_runtime(name, caller)
    result: object = _original(name, globals, locals, fromlist, level)
    return result


def _guard_dynamic(name: str, package: str | None = None) -> ModuleType:
    if name.partition(".")[0] in _harness:
        frame = inspect.currentframe()
        if frame and frame.f_back:
            caller = inspect.getmodule(frame.f_back)
            _require_runtime(name, caller.__name__ if caller else None)
    return _dynamic(name, package)


class _WatchImports:
    @staticmethod
    def find_spec(
        fullname: str, path: Sequence[str] | None = None, target: ModuleType | None = None
    ) -> ModuleSpec | None:
        """Check the spec that will be loaded, before code can restore sys.modules."""
        root = fullname.partition(".")[0]
        if root == "langgraph":
            _block("external langgraph import")
        if root != "domain_kernel":
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is None:
            raise ModuleNotFoundError(fullname, name=fullname)
        locations = list(spec.submodule_search_locations or ())
        if spec.origin is not None:
            locations.append(spec.origin)
        if not locations or any(not Path(p).resolve().is_relative_to(_base) for p in locations):
            _block("SDK origin " + fullname)
        return spec


def _audit(event: str, args: tuple[object, ...]) -> None:
    # Direct file loaders can execute a module without consulting sys.meta_path.
    if event == "exec" and isinstance(args[0], CodeType):
        filename = args[0].co_filename
        if "/domain_kernel/" in filename and not Path(filename).resolve().is_relative_to(_base):
            _block("SDK origin " + filename)
    if event == "socket.connect":
        match args[1]:
            case (str() as host, int() as port) | (str() as host, int() as port, int(), int()):
                if (host, str(port)) != (
                    os.environ.get("DK_PROBE_DB_HOST"),
                    os.environ.get("DK_PROBE_DB_PORT"),
                ):
                    _block("outbound network")
            case _:
                pass
    if (
        event in {"subprocess.Popen", "os.posix_spawn", "os.exec"}
        and args
        and isinstance(args[0], str)
    ):
        executable = Path(args[0]).name.lower()
        if executable in {"java", "java.exe", "javaw", "javac"} or "sabrina" in executable:
            _block("java or reasoning worker")


def _origins() -> None:
    for name, module in tuple(sys.modules.items()):
        root = name.partition(".")[0]
        if root == "langgraph":
            _record("forbidden loaded langgraph")
        if root != "domain_kernel" or not module:
            continue
        paths = [Path(module.__file__)] if module.__file__ else []
        if hasattr(module, "__path__"):
            paths.extend(Path(p) for p in module.__path__)
        if not paths or any(not p.resolve().is_relative_to(_base) for p in paths):
            _record("forbidden SDK origin " + name)
    _record("finished " + _identity)


if __name__ in {"_dk_consumer_observer", "sitecustomize"}:
    # The detached bundle consumer forbids opening any files after startup.
    _events = os.open(
        Path(__file__).with_name("consumer-events.txt"),
        os.O_APPEND | os.O_CREAT | os.O_WRONLY,
        0o600,
    )
    _base = Path(__file__).resolve().parent / "domain_kernel"
    sys.meta_path.insert(0, _WatchImports())
    sys.addaudithook(_audit)
    _harness = set(os.environ.get("DK_HARNESS_IMPORTS", "").split(",")) - {""}
    _runtime = set(os.environ.get("DK_RUNTIME_IMPORTS", "").split(",")) | {"domain_kernel"}
    if _harness:
        _original = _saved_import()
        _dynamic = importlib.import_module
        builtins.__import__ = _guard_import
        importlib.import_module = _guard_dynamic
    _identity = f"{os.getpid()}:{process_tag(sys.orig_argv[1:], site=_base.parent)}"
    _record("started " + _identity)
    _ = atexit.register(os.close, _events)
    _ = atexit.register(_origins)
