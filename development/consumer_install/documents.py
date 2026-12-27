"""Process synthetic ODT and WAV files through the installed parsers without weights."""

from __future__ import annotations

import asyncio
import os
import sys
import wave
from collections.abc import Sized
from importlib import import_module
from pathlib import Path
from typing import Protocol, runtime_checkable
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

import domain_kernel as dk
from domain_kernel.configuration import DoclingParser, FilesystemReader, Parsers, Retention

_WITNESS = "Record the delivery signature."
_RATE = 16000


def _write_odt(path: Path) -> None:
    mime = "application/vnd.oasis.opendocument.text"
    ns = "urn:oasis:names:tc:opendocument:xmlns"
    with ZipFile(path, "w") as archive:
        archive.writestr(ZipInfo(filename="mimetype"), mime)
        archive.writestr(
            ZipInfo(filename="META-INF/manifest.xml"),
            "".join(
                (
                    f'<manifest:manifest xmlns:manifest="{ns}:manifest:1.0" ',
                    'manifest:version="1.2">',
                    f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>',
                    '<manifest:file-entry manifest:full-path="content.xml" ',
                    'manifest:media-type="text/xml"/>',
                    "</manifest:manifest>",
                )
            ),
        )
        archive.writestr(
            ZipInfo(filename="content.xml"),
            "".join(
                (
                    f'<office:document-content xmlns:office="{ns}:office:1.0" ',
                    f'xmlns:text="{ns}:text:1.0" office:version="1.2">',
                    f"<office:body><office:text><text:p>{_WITNESS}</text:p></office:text></office:body>",
                    "</office:document-content>",
                )
            ),
        )


async def _ingest(
    *, directory: Path, kind: dk.DocumentFormat, file: Path, checkpoint: Path | None
) -> None:
    config = dk.ClientConfiguration(
        base_dir=directory,
        readers=[FilesystemReader(name="inputs", root="inputs")],
        parsers=Parsers(documents=DoclingParser(asr_model_path=checkpoint)),
        retention=Retention(extracted_text=True),
    )
    project = await dk.Client(actor="depot", config=config).create_project(name="delivery")
    source = await project.ingest_source(
        name="policy", source=dk.Document(path=file.name, kind=kind)
    )
    await asyncio.to_thread(file.unlink)
    reopened = await dk.Client(actor="depot", config=config).get_project(name="delivery")
    for item in source.evidence:
        if (await reopened.get_evidence(evidence=item)).excerpt == _WITNESS:
            if kind is dk.DocumentFormat.AUDIO and (
                not isinstance(item.locator, dk.DocumentSpan)
                or item.locator.section != "media/0.000000/1.000000"
            ):
                raise ValueError("Transcript lacks the scripted one-second interval")
            return
    raise ValueError("Expected retained evidence is absent")


@runtime_checkable
class _Whisper(Protocol):
    def load_audio(self, path: str, /) -> object: ...


class _ScriptedTranscription:
    """Replace only the trained model. Decode the actual WAV through Whisper and FFmpeg."""

    def __init__(self) -> None:
        self.decoded: list[int] = []

    def transcribe(self, path: str, **_options: object) -> dict[str, object]:
        """Supply a deterministic timed result after verifying the real decoder."""
        whisper = import_module("whisper")
        if not isinstance(whisper, _Whisper):
            raise TypeError("Missing Whisper decoder")
        audio = whisper.load_audio(path)
        if not isinstance(audio, Sized) or len(audio) != _RATE:
            raise ValueError("Whisper did not decode one second of audio")
        self.decoded.append(len(audio))
        return {"segments": [{"text": _WITNESS, "start": 0.0, "end": 1.0}]}


async def _missing(
    *, directory: Path, file: Path, kind: dk.DocumentFormat, checkpoint: Path | None, reason: str
) -> None:
    target = directory / reason.replace(" ", "-")
    duplicate = target / "inputs" / file.name
    duplicate.parent.mkdir(parents=True)
    _ = await asyncio.to_thread(duplicate.write_bytes, await asyncio.to_thread(file.read_bytes))
    try:
        await _ingest(directory=target, kind=kind, file=duplicate, checkpoint=checkpoint)
    except dk.MissingCapabilityError as exc:
        if reason not in str(exc):
            raise
        _ = sys.stdout.write(f"Refused missing {reason}: {exc}\n")
    else:
        raise AssertionError("Accepted missing " + reason)


async def main(*, directory: Path, media: bool) -> None:
    """Exercise one specific extension with network downloads disabled."""
    inputs = directory / "inputs"
    inputs.mkdir(parents=True)
    if not media:
        odt = inputs / "policy.odt"
        _write_odt(odt)
        with patch(
            "domain_kernel.sources.infrastructure.docling_documents.find_spec", return_value=None
        ) as missing:
            await _missing(
                directory=directory,
                file=odt,
                kind=dk.DocumentFormat.ODT,
                checkpoint=None,
                reason="documents-specialty",
            )
            missing.assert_called_with("odfdo")
        await _ingest(directory=directory, kind=dk.DocumentFormat.ODT, file=odt, checkpoint=None)
        _ = sys.stdout.write("Reopened synthetic ODT evidence with odfdo\n")
        return
    wav = inputs / "delivery.wav"
    with wave.open(str(wav), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(_RATE)
        stream.writeframes(b"\x00\x00" * _RATE)
    await _missing(
        directory=directory,
        file=wav,
        kind=dk.DocumentFormat.AUDIO,
        checkpoint=None,
        reason="Whisper checkpoint",
    )
    marker = directory / "scripted.marker"
    _ = marker.write_text("Synthetic transcript. No model weights.")
    with patch.dict(os.environ, {"PATH": ""}):
        await _missing(
            directory=directory,
            file=wav,
            kind=dk.DocumentFormat.AUDIO,
            checkpoint=marker,
            reason="ffmpeg",
        )
    model = _ScriptedTranscription()
    with patch("whisper.load_model", return_value=model) as load:
        await _ingest(
            directory=directory, kind=dk.DocumentFormat.AUDIO, file=wav, checkpoint=marker
        )
        load.assert_called_once()
        if load.call_args.kwargs["name"] != str(marker) or model.decoded != [_RATE]:
            raise ValueError("Installed audio pipeline did not use the local scripted model")
        _ = sys.stdout.write(
            f"Decoded {model.decoded} samples and reopened scripted transcript evidence\n"
        )


if __name__ == "__main__":
    asyncio.run(main(directory=Path.cwd(), media=sys.argv[1] == "media"))
