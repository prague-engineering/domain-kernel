"""Run only with host-enforced egress denial and a clean Git export of the pinned SDK."""

from __future__ import annotations

import json
import subprocess
import sys
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.diagnostics.archive import MINIATURE, READER, miniature, verified

_EXPORT = "cd2fd0a78db00bac37c5ef44f300a98fdf65606082a6565ed005cca640810f42"
# The isolated interpreter receives verified bytes on stdin and no archive path.
_CHILD = """
import sys, base64, json
def observe(event, args):
    if event in ("socket.connect", "socket.sendto", "socket.getaddrinfo"):
        raise RuntimeError("Unexpected network attempt")
    if event == "open" and str(args[0]).endswith(("invoice.json","estimate.json")):
        raise RuntimeError("Reader reopened an archive path")
sys.addaudithook(observe)
from domain_kernel.discovery.infrastructure import local_replay
from pathlib import Path
if Path(local_replay.__file__).resolve()!=Path(sys.argv[1]):
    raise RuntimeError("Wrong historical reader")
for digest, encoded in json.load(sys.stdin):
    reply=local_replay._read_response(digest="sha256:"+digest,payload=base64.b64decode(encoded))
    print("decode",reply.model_id)
"""


def _check_export(src: Path) -> None:
    package = src / "domain_kernel"
    if set(src.iterdir()) != {package} or package.is_symlink():
        raise ValueError("Supply the clean historical src export")
    checksum = sha256()
    for path in sorted(package.rglob("*")):
        if path.is_symlink():
            raise ValueError("Unexpected link in Git export")
        if path.is_file():
            checksum.update(
                path.relative_to(package).as_posix().encode()
                + b"\0"
                + sha256(path.read_bytes()).digest()
            )
    if checksum.hexdigest() != _EXPORT:
        raise ValueError("Different historical SDK")


def _decode(src: Path, payloads: tuple[bytes, ...]) -> list[str]:
    path = src / "domain_kernel/discovery/infrastructure/local_replay.py"
    batch = [
        (entry.sha256, b64encode(content).decode())
        for entry, content in zip(MINIATURE.files, payloads, strict=True)
    ]
    result = subprocess.run(  # noqa: S603 - Fixed interpreter, pinned sources and script, no shell.
        [sys.executable, "-P", "-s", "-B", "-c", _CHILD, str(path)],
        cwd="/",
        env={"PYTHONPATH": str(src)},
        input=json.dumps(batch),
        text=True,
        check=True,
        capture_output=True,
        timeout=60,
    )
    return result.stdout.splitlines()


def _exercise(root: Path, case: str, src: Path) -> list[str]:
    last = root / "invoice.json"
    if case != "absent":
        miniature(root)
    match case:
        case "renamed":
            _ = last.rename(root / "other")
        case "missing":
            last.unlink()
        case "permissions":
            last.chmod(0o640)
        case "changed":
            _ = last.write_bytes(b"x" * MINIATURE.files[-1].size)
        case _:
            pass
    try:
        record = verified(root, manifest=MINIATURE, authorized_digest=MINIATURE.digest())
        if record is None:
            return ["unavailable"]
        if case == "replaced":
            _ = last.rename(root.parent / "old")
            _ = last.write_bytes(b"{}")
            last.chmod(0o600)
        payloads = record.payloads()
    except ValueError as error:
        return [str(error)]
    sys.audit("diagnostics.archive.verified")
    return _decode(src, payloads)


def main() -> None:
    """Observe verifier opens independently from the pinned subprocess."""
    src = Path("local/pin/src").resolve()
    _check_export(src)
    events: list[str] = []

    def observe(event: str, args: tuple[object, ...]) -> None:
        if event in ("socket.connect", "socket.sendto", "socket.getaddrinfo"):
            raise RuntimeError("Unexpected network attempt")
        if (
            event == "open"
            and str(args[0]).endswith(("estimate.json", "invoice.json"))
            and args[1] is None
        ):
            events.append("open " + Path(str(args[0])).name)
        if event == "diagnostics.archive.verified":
            events.append("verified")
        if event == "subprocess.Popen" and args[0] == sys.executable:
            events.append("reader")

    sys.addaudithook(observe)
    opens = ["open estimate.json", "open invoice.json"]
    expected = {
        "absent": ["unavailable"],
        "renamed": ["Invalid archive inventory"],
        "missing": ["Invalid archive inventory"],
        "permissions": ["Unsafe or changed archive"],
        "changed": [*opens, "Invalid archive digest"],
        "replaced": [*opens, "Changed archive object"],
        "valid": [
            *opens,
            "verified",
            "reader",
            "decode miniature/estimate",
            "decode miniature/invoice",
        ],
    }
    for case, want in expected.items():
        events.clear()
        with TemporaryDirectory() as directory:
            events.extend(_exercise(Path(directory) / "miniature", case, src))
        if events != want:
            message = f"Unexpected {case} sequence {events}"
            raise RuntimeError(message)
        _ = sys.stdout.write(json.dumps([READER, case, events]) + "\n")


if __name__ == "__main__":
    main()
