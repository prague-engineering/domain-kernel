"""Optional local Docling conversion of verified document inputs."""

from __future__ import annotations

import sys
from hashlib import file_digest
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path, PurePosixPath
from shutil import which
from subprocess import CalledProcessError, TimeoutExpired
from typing import TYPE_CHECKING, Literal, Protocol, final, override, runtime_checkable
from zipfile import BadZipFile

from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.source_read_error import SourceReadError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.sources.application.contracts import CSV, PDF, Document, Excel, document_kind
from domain_kernel.sources.application.ports import FormatParser
from domain_kernel.sources.domain.bounds import BoundExceededError, read_size
from domain_kernel.sources.domain.coverage import CoverageStatus, CoverageUnit
from domain_kernel.sources.domain.document_formats import (
    DOCUMENT_EXTENSIONS,
    DocumentFormat,
    document_extension,
)
from domain_kernel.sources.domain.normalized_budget import NormalizedBudget
from domain_kernel.sources.domain.parsed import DocumentSpan, ExternalLocation
from domain_kernel.sources.infrastructure.docling.conversion import _Conversion
from domain_kernel.sources.infrastructure.docling_tables import (
    check_workbook,
    csv_options,
    csv_payload,
    empty_table_unit,
    excel_options,
)
from domain_kernel.sources.infrastructure.local_tokenizer import local_encoding, vocabulary
from domain_kernel.sources.infrastructure.mappers.docling_document_mapper import (
    DoclingDocumentMapper,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from docling_core.transforms.chunker.base import BaseChunker

    from domain_kernel.sources.application.contracts import FileDescriptor
    from domain_kernel.sources.application.ports import AcquiredSource
    from domain_kernel.sources.domain.models import ProcessingLimits
    from domain_kernel.sources.domain.parsed import ParsedTable, ParsedText
    from domain_kernel.sources.infrastructure.docling.result import _Result


_MISSING_EXTRA = "Install the Domain Kernel documents extra."
_MISSING_MODELS = (
    "Provision the selected Docling models in the configured local artifacts directory."
)


class _Converter(Protocol):
    def convert(
        self,
        *,
        source: object,
        max_file_size: int,
        max_num_pages: int,
        page_range: tuple[int, int],
        raises_on_error: bool,
    ) -> _Result: ...


@runtime_checkable
class _Docling(Protocol):
    def InputFormat(self, value: str, /) -> str: ...  # noqa: N802 - Docling type.
    def DocumentStream(self, *, name: str, stream: BytesIO) -> object: ...  # noqa: N802
    def DocumentConverter(  # noqa: N802 - Docling constructor.
        self,
        *,
        allowed_formats: list[str],
        format_options: dict[str, object],
    ) -> _Converter: ...
    def NativePdfFormatOption(self, *, pipeline_options: object) -> object: ...  # noqa: N802
    def PdfFormatOption(self, *, pipeline_options: object) -> object: ...  # noqa: N802


@runtime_checkable
class _PipelineOptions(Protocol):
    def NativePdfPipelineOptions(  # noqa: N802 - Docling constructor.
        self,
        *,
        parser_threads: int,
        document_timeout: int | None,
    ) -> object: ...
    def PdfPipelineOptions(  # noqa: N802, PLR0913 - Exact upstream constructor.
        self,
        *,
        artifacts_path: Path,
        accelerator_options: object,
        document_timeout: int | None,
        enable_remote_services: bool,
        do_ocr: bool,
        do_table_structure: bool,
        ocr_options: object,
    ) -> object: ...
    def RapidOcrOptions(  # noqa: N802 - Docling constructor.
        self,
        *,
        lang: list[str],
        backend: str,
        force_full_page_ocr: bool,
    ) -> object: ...


@runtime_checkable
class _Accelerator(Protocol):
    def AcceleratorOptions(self, *, num_threads: int, device: str) -> object: ...  # noqa: N802


def _load(*, module: str) -> object:
    try:
        return import_module(name=module)
    except ImportError:
        raise MissingCapabilityError(message=_MISSING_EXTRA) from None


def _directory_digest(*, directory: Path, folders: Sequence[Path], missing: str) -> str:
    try:
        files: list[tuple[str, str]] = []
        for folder in folders:
            if not folder.is_dir() or folder.is_symlink():
                raise MissingCapabilityError(message=missing)
            found = False
            for path in sorted(folder.rglob("*")):
                relative = path.relative_to(directory)
                if any(part.startswith(".") for part in relative.parts):
                    continue
                if path.is_symlink():
                    raise MissingCapabilityError(message=missing)
                if path.is_file():
                    found = True
                    with path.open("rb") as stream:
                        files.append(
                            (relative.as_posix(), file_digest(stream, "sha256").hexdigest())
                        )
            if not found:
                raise MissingCapabilityError(message=missing)
    except OSError:
        raise MissingCapabilityError(message=missing) from None
    return Hashing.hash_json(value=tuple(files)).value


def _assets_digest(*, directory: Path, ocr: bool) -> str:
    folders = [
        directory / "docling-project--docling-layout-heron",
        directory / "docling-project--docling-models",
    ]
    if ocr:
        folders.append(directory / "RapidOcr")
    return _directory_digest(directory=directory, folders=folders, missing=_MISSING_MODELS)


def _read_document(*, content: AcquiredSource, maximum: int) -> bytes:
    payload = content.stream.read(size=read_size(extent=content.byte_length, maximum=maximum))
    if len(payload) > maximum:
        raise BoundExceededError(
            path="processing.max_source_bytes",
            observed=len(payload),
            message="Select a smaller document.",
        )
    if len(payload) != content.byte_length:
        raise SourceReadError(message="Supply the complete inspected document.")
    return payload


def _page_range(*, descriptor: FileDescriptor, limits: ProcessingLimits) -> tuple[int, int]:
    if isinstance(descriptor, PDF):
        pages = descriptor.selected_pages(max_pages=limits.max_pages)
        if pages is not None:
            return pages[0], pages[-1]
    return (1, limits.max_pages)


def _convert(  # noqa: PLR0913 - One bounded conversion request.
    *,
    converter: _Converter,
    docling: _Docling,
    payload: bytes,
    name: str,
    descriptor: FileDescriptor,
    limits: ProcessingLimits,
    kind: DocumentFormat,
) -> _Conversion:
    page_range = _page_range(descriptor=descriptor, limits=limits)
    try:
        with BytesIO(payload) as stream:
            result = converter.convert(
                source=docling.DocumentStream(name=name, stream=stream),
                max_file_size=max(limits.max_source_bytes, len(payload)),
                # Docling applies max_num_pages to the entire input, even for an
                # explicitly bounded interval. In that case page_range is the limit.
                max_num_pages=sys.maxsize
                if isinstance(descriptor, PDF) and descriptor.pages is not None
                else limits.max_pages,
                page_range=page_range,
                raises_on_error=False,
            )
    except ImportError:
        raise MissingCapabilityError(
            message=f"Install the Docling backend for {kind.value}."
        ) from None
    except TimeoutExpired:
        raise ResourceLimitError(
            message=f"Docling conversion timed out for {kind.value}."
        ) from None
    except CalledProcessError:
        raise SourceReadError(
            message=f"The local converter could not open the {kind.value} source."
        ) from None
    except (OSError, RuntimeError, ValueError):
        raise SourceReadError(
            message="Check the document format and the configured Docling models."
        ) from None
    return _conversion(
        result=result, kind=kind, descriptor=descriptor, limits=limits, page_range=page_range
    )


def _conversion(
    *,
    result: _Result,
    kind: DocumentFormat,
    descriptor: FileDescriptor,
    limits: ProcessingLimits,
    page_range: tuple[int, int],
) -> _Conversion:
    paginated = kind in (DocumentFormat.PDF, DocumentFormat.IMAGE, DocumentFormat.METS_GBS)
    partial = result.status.value == "partial_success" and (
        paginated or kind in (DocumentFormat.AUDIO, DocumentFormat.VIDEO)
    )
    if result.status.value != "success" and not partial:
        categories = {error.category.value for error in result.errors if error.category is not None}
        if result.input.page_count > limits.max_pages:
            raise BoundExceededError(
                path="processing.max_pages",
                observed=result.input.page_count,
                message="Select fewer Excel worksheets."
                if kind is DocumentFormat.XLSX
                else "Select fewer physical PDF pages.",
            )
        if categories.intersection({"timeout", "capacity"}):
            raise ResourceLimitError(
                message="Keep the document within the configured parser limits."
            )
        raise SourceReadError(
            message=f"Supply a readable {kind.value} source and valid selections."
        )
    start, end = page_range
    last = min(end, result.input.page_count) if paginated else 0
    pages = (
        descriptor.selected_pages(max_pages=limits.max_pages)
        if isinstance(descriptor, PDF)
        else None
    )
    if pages is not None:
        if last < end:
            raise SourceReadError(message="Select existing PDF pages.")
        selected = pages
    elif paginated:
        selected = tuple(range(start, last + 1))
    else:
        selected = tuple(sorted(result.document.pages))
    if selected and (len(selected) > limits.max_pages or selected[-1] > limits.max_pages):
        raise ResourceLimitError(message="Keep the document within the configured page limit.")
    return _Conversion(
        document=result.document,
        page_count=result.input.page_count if kind is DocumentFormat.PDF else None,
        selected_pages=selected,
        page_status=(
            DoclingDocumentMapper.page_status(result=result, selected=selected)
            if paginated
            else dict.fromkeys(selected, CoverageStatus.EMPTY)
        ),
        deferred_media=partial and kind in (DocumentFormat.AUDIO, DocumentFormat.VIDEO),
    )


def _omitted_pages(
    *, converted: _Conversion, total: int, limits: ProcessingLimits
) -> Iterator[CoverageUnit]:
    """Describe the omitted tail as an interval without expanding beyond the page cap."""
    selected = set(converted.selected_pages)
    for page in range(1, min(total, limits.max_pages) + 1):
        if page not in selected:
            yield CoverageUnit(
                locator=DocumentSpan(page=page, start=0, end=1), status=CoverageStatus.OMITTED
            )
    if total > limits.max_pages:
        yield CoverageUnit(
            locator=ExternalLocation(key=f"pdf/pages/{limits.max_pages + 1}-{total}"),
            status=CoverageStatus.OMITTED,
        )


def _validate_custom_chunker(*, chunker: object, fingerprint: str | None) -> None:
    from docling_core.transforms.chunker.base import BaseChunker  # noqa: PLC0415 -- optional integration

    if not isinstance(chunker, BaseChunker) or not fingerprint or not fingerprint.strip():
        raise ValueError("Supply a Docling chunker and its versioned configuration fingerprint.")


_LEGACY_OFFICE = {DocumentFormat.DOC, DocumentFormat.XLS, DocumentFormat.PPT, DocumentFormat.RTF}
_TRANSCRIPTS = {DocumentFormat.AUDIO, DocumentFormat.VIDEO, DocumentFormat.VTT}
_OPTIONAL_BACKENDS = {
    DocumentFormat.ODT: "odfdo",
    DocumentFormat.ODS: "odfdo",
    DocumentFormat.ODP: "odfdo",
    DocumentFormat.XML_XBRL: "arelle",
}
_MISSING_TAXONOMY = "Configure a local XBRL taxonomy directory for Docling."


def _prerequisites(*, kind: DocumentFormat) -> None:
    if kind in _LEGACY_OFFICE and which("soffice") is None and which("libreoffice") is None:
        raise MissingCapabilityError(message=f"Install LibreOffice for {kind.value} files.")
    if kind in _OPTIONAL_BACKENDS and find_spec(_OPTIONAL_BACKENDS[kind]) is None:
        raise MissingCapabilityError(
            message=f"Install the documents-specialty extra for {kind.value} files."
        )


def _ebcdic_options(*, descriptor: Document) -> object:
    from docling.datamodel.backend_options import EbcdicBackendOptions  # noqa: PLC0415
    from docling.document_converter import EbcdicFormatOption  # noqa: PLC0415

    return EbcdicFormatOption(
        backend_options=EbcdicBackendOptions.model_validate({"layout": descriptor.record_layout})
    )


def _xbrl_options(*, taxonomy: Path | None) -> object:
    if taxonomy is None or not taxonomy.is_dir():
        raise MissingCapabilityError(message=_MISSING_TAXONOMY)
    from docling.datamodel.backend_options import XBRLBackendOptions  # noqa: PLC0415
    from docling.document_converter import XBRLFormatOption  # noqa: PLC0415

    return XBRLFormatOption(
        backend_options=XBRLBackendOptions.model_validate(
            {
                "taxonomy": taxonomy,
                "enable_local_fetch": True,
                "enable_remote_fetch": False,
            }
        )
    )


def _media_options(*, checkpoint: Path | None, timeout: int | None) -> object:
    if checkpoint is None or not checkpoint.is_file():
        raise MissingCapabilityError(
            message="Configure a local Whisper checkpoint for audio or video."
        )
    if which("ffmpeg") is None or find_spec("whisper") is None:
        raise MissingCapabilityError(
            message="Install ffmpeg and the documents-media extra for audio or video."
        )
    from docling.datamodel.asr_model_specs import WHISPER_TINY_NATIVE  # noqa: PLC0415
    from docling.datamodel.pipeline_options import AsrPipelineOptions  # noqa: PLC0415
    from docling.document_converter import AudioFormatOption  # noqa: PLC0415

    return AudioFormatOption(
        pipeline_options=AsrPipelineOptions(
            asr_options=WHISPER_TINY_NATIVE.model_copy(update={"repo_id": str(checkpoint)}),
            enable_remote_services=False,
            document_timeout=timeout,
        )
    )


@final
class DoclingParser(FormatParser):
    """Convert explicitly supplied documents with a configured Docling pipeline."""

    def __init__(
        self,
        *,
        artifacts_path: Path | None = None,
        ocr: bool = False,
        asr_model_path: Path | None = None,
        xbrl_taxonomy_path: Path | None = None,
    ) -> None:
        """Select the native pipeline or local layout, table, and optional English OCR models."""
        RuntimeTypeValidation.require_exact(value=ocr, expected=bool, field="Enable document OCR")
        if ocr and artifacts_path is None:
            raise MissingCapabilityError(message=_MISSING_MODELS)
        self._artifacts_path = None if artifacts_path is None else Path(artifacts_path)
        self._ocr = ocr
        self._asr_model_path = asr_model_path
        self._xbrl_taxonomy_path = xbrl_taxonomy_path
        self._chunking: Literal["hybrid", "hierarchical"] | BaseChunker | None = None
        self._chunker_fingerprint: str | None = None
        self._chunk_tokens = 2048
        self._tokenizer_path: Path | None = None
        self._approved_version: str | None = None
        self._asset_root: Path | None = None

    @classmethod
    def for_discovery(  # noqa: PLR0913 - Exposes the explicit chunker and local model settings.
        cls,
        *,
        chunking: Literal["hybrid", "hierarchical"] | BaseChunker = "hybrid",
        chunker_fingerprint: str | None = None,
        chunk_tokens: int = 2048,
        tokenizer_path: Path | None = None,
        approved_version: str | None = None,
        asset_root: Path | None = None,
        artifacts_path: Path | None = None,
        ocr: bool = False,
        asr_model_path: Path | None = None,
        xbrl_taxonomy_path: Path | None = None,
    ) -> DoclingParser:
        """Capture native document chunks alongside the original evidence."""
        if type(chunk_tokens) is not int or chunk_tokens < 1:
            raise ValueError("Supply a positive chunk token limit.")
        if isinstance(chunking, str):
            if chunking not in ("hybrid", "hierarchical") or chunker_fingerprint is not None:
                raise ValueError("Choose hybrid or hierarchical for a built-in chunker.")
        else:
            _validate_custom_chunker(chunker=chunking, fingerprint=chunker_fingerprint)
        parser = cls(
            artifacts_path=artifacts_path,
            ocr=ocr,
            asr_model_path=asr_model_path,
            xbrl_taxonomy_path=xbrl_taxonomy_path,
        )
        parser._tokenizer_path = tokenizer_path
        parser._approved_version = approved_version
        parser._asset_root = asset_root
        parser._chunking = chunking
        parser._chunker_fingerprint = chunker_fingerprint
        parser._chunk_tokens = chunk_tokens
        return parser

    @property
    @override
    def parser_id(self) -> str:
        """Identify the configured document conversion semantics."""
        if self._artifacts_path is None:
            return "domain-kernel/docling-native-v2"
        return (
            "domain-kernel/docling-layout-ocr-v2"
            if self._ocr
            else "domain-kernel/docling-layout-v2"
        )

    @property
    def required_assets(self) -> tuple[str, ...]:
        """Describe provisioning requirements without opening a local file or parser."""
        names = ["Docling"]
        if self._chunking == "hybrid":
            names.append("o200k_base tokenizer")
        if self._artifacts_path is not None:
            names.append("document model artifacts")
        if self._asr_model_path is not None:
            names.append("speech model")
        if self._xbrl_taxonomy_path is not None:
            names.append("XBRL taxonomy")
        return tuple(names)

    def _check_locations(self) -> None:
        """Refuse substituted paths or files outside the selected asset root."""
        if self._asset_root is not None:
            if self._asset_root.is_symlink() or not self._asset_root.is_dir():
                raise MissingCapabilityError(message="Restore the approved asset directory.")
            if self._chunking == "hybrid" and self._tokenizer_path is None:
                raise MissingCapabilityError(message="Select a tokenizer inside the asset root.")
        for path in (
            self._artifacts_path,
            self._asr_model_path,
            self._xbrl_taxonomy_path,
            self._tokenizer_path,
        ):
            if path is None:
                continue
            try:
                if path.is_symlink() or (
                    self._asset_root is not None
                    and not path.resolve().is_relative_to(self._asset_root.resolve())
                ):
                    raise MissingCapabilityError(
                        message="Restore the approved local asset inside its configured root."
                    )
            except OSError:
                raise MissingCapabilityError(message="Restore the approved local asset.") from None

    @property
    @override
    def parser_version(self) -> str:
        """Identify the installed parser implementations and explicitly supplied model assets."""
        self._check_locations()
        if self._chunking == "hybrid":
            _ = vocabulary(path=self._tokenizer_path)
        try:
            versions = "/".join(
                version(distribution_name=name)
                for name in ("docling", "docling-core", "docling-parse")
            )
        except PackageNotFoundError:
            raise MissingCapabilityError(message=_MISSING_EXTRA) from None
        if self._artifacts_path is not None:
            versions += f"/{_assets_digest(directory=self._artifacts_path, ocr=self._ocr)}"
        if self._asr_model_path is not None:
            try:
                with self._asr_model_path.open("rb") as checkpoint:
                    versions += f"/asr/{file_digest(checkpoint, 'sha256').hexdigest()}"
            except OSError:
                raise MissingCapabilityError(
                    message="Configure a readable local Whisper checkpoint."
                ) from None
        if (taxonomy := self._xbrl_taxonomy_path) is not None:
            fingerprint = _directory_digest(
                directory=taxonomy, folders=(taxonomy,), missing=_MISSING_TAXONOMY
            )
            versions += f"/xbrl/{fingerprint}"
        actual = versions + self._chunk_version
        if self._approved_version is not None and actual != self._approved_version:
            raise MissingCapabilityError(
                message="Restore the approved parser version and local model assets."
            )
        return actual

    @property
    def _chunk_version(self) -> str:
        if self._chunking is None:
            return ""
        if self._chunker_fingerprint is not None:
            return f"/custom/{self._chunker_fingerprint}"
        if self._chunking == "hierarchical":
            return "/hierarchical-v1"
        return f"/hybrid-v1/o200k_base/{self._chunk_tokens}/{version('tiktoken')}"

    def _chunks(
        self,
        *,
        document: object,
        selected_pages: Sequence[int],
        budget: NormalizedBudget,
    ) -> Iterator[ParsedText]:
        from docling_core.transforms.chunker.hierarchical_chunker import HierarchicalChunker  # noqa: PLC0415 -- lazy optional chunking adapter
        from docling_core.types.doc.document import DoclingDocument  # noqa: PLC0415 -- lazy optional chunking adapter

        if not isinstance(document, DoclingDocument):
            raise SourceReadError(message="Expected a native Docling document for chunking.")
        if self._chunking == "hybrid":
            from docling_core.transforms.chunker.hybrid_chunker import HybridChunker  # noqa: PLC0415 -- lazy optional chunking adapter
            from docling_core.transforms.chunker.tokenizer.openai import OpenAITokenizer  # noqa: PLC0415 -- lazy optional chunking adapter

            chunker = HybridChunker(
                tokenizer=OpenAITokenizer(
                    tokenizer=local_encoding(path=self._tokenizer_path),
                    max_tokens=self._chunk_tokens,
                )
            )
        elif self._chunking == "hierarchical":
            chunker = HierarchicalChunker()
        elif self._chunking is not None:
            chunker = self._chunking
        else:
            return
        yield from DoclingDocumentMapper.from_chunks(
            chunks=chunker.chunk(dl_doc=document),
            selected_pages=selected_pages,
            budget=budget,
        )

    def _pdf_options(self, *, docling: _Docling, timeout: int | None) -> object:
        options = _load(module="docling.datamodel.pipeline_options")
        if not isinstance(options, _PipelineOptions):
            raise MissingCapabilityError(message=_MISSING_EXTRA)
        if self._artifacts_path is None:
            return docling.NativePdfFormatOption(
                pipeline_options=options.NativePdfPipelineOptions(
                    parser_threads=1,
                    document_timeout=timeout,
                ),
            )
        return docling.PdfFormatOption(pipeline_options=self._layout_options(timeout=timeout))

    def _layout_options(self, *, timeout: int | None) -> object:
        if self._artifacts_path is None:
            raise MissingCapabilityError(message=_MISSING_MODELS)
        options = _load(module="docling.datamodel.pipeline_options")
        if not isinstance(options, _PipelineOptions):
            raise MissingCapabilityError(message=_MISSING_EXTRA)
        accelerator = _load(module="docling.datamodel.accelerator_options")
        if not isinstance(accelerator, _Accelerator):
            raise MissingCapabilityError(message=_MISSING_EXTRA)
        return options.PdfPipelineOptions(
            artifacts_path=self._artifacts_path,
            accelerator_options=accelerator.AcceleratorOptions(num_threads=1, device="cpu"),
            document_timeout=timeout,
            enable_remote_services=False,
            do_ocr=self._ocr,
            do_table_structure=True,
            ocr_options=options.RapidOcrOptions(
                lang=["en"],
                backend="torch",
                force_full_page_ocr=self._ocr,
            ),
        )

    @override
    def parse(
        self, *, content: AcquiredSource, descriptor: FileDescriptor, limits: ProcessingLimits
    ) -> Iterator[ParsedText | ParsedTable | CoverageUnit]:
        """Convert verified bytes using the corresponding local Docling backend."""
        _ = self.parser_version
        kind = document_kind(descriptor=descriptor)
        if kind is None:
            raise TypeError("Select a Docling document descriptor.")
        _prerequisites(kind=kind)
        payload = _read_document(content=content, maximum=limits.max_source_bytes)
        docling = _load(module="docling.document_converter")
        if not isinstance(docling, _Docling):
            raise MissingCapabilityError(message=_MISSING_EXTRA)
        selected = docling.InputFormat(kind.value)
        tables: list[ParsedTable] = []
        coverage: list[CoverageUnit] = []
        if kind is DocumentFormat.CSV:
            csv = (
                descriptor
                if isinstance(descriptor, CSV)
                else CSV(location=descriptor.resolved_location())
            )
            payload = csv_payload(raw=payload, descriptor=csv, limits=limits)
            option = csv_options(descriptor=csv, limits=limits, tables=tables, coverage=coverage)
        else:
            option = self._format_options(
                kind=kind,
                descriptor=descriptor,
                docling=docling,
                limits=limits,
                payload=payload,
                tables=tables,
                coverage=coverage,
            )
        converter = docling.DocumentConverter(
            allowed_formats=[selected],
            format_options={selected: option} if option is not None else {},
        )
        original_name = PurePosixPath(content.origin.location).name
        extension = document_extension(name=original_name)
        aliases = DOCUMENT_EXTENSIONS[kind]
        name = f"source.{extension if extension in aliases else aliases[0]}"
        converted = _convert(
            converter=converter,
            docling=docling,
            payload=payload,
            name=name,
            descriptor=descriptor,
            limits=limits,
            kind=kind,
        )
        if kind is DocumentFormat.CSV:
            yield from tables
            yield from coverage
            return
        if kind in (DocumentFormat.XLSX, DocumentFormat.XLS):
            yield from coverage
            for table in tables:
                yield table
                yield from empty_table_unit(
                    table=table,
                    header_row=descriptor.header_row if isinstance(descriptor, Excel) else 1,
                )
            return
        # Account for the native conversion before the mapper discards unselected pages.
        budget = NormalizedBudget(limits=limits)
        yield from DoclingDocumentMapper.from_document(converted=converted, budget=budget)
        if converted.page_count is not None:
            yield from _omitted_pages(
                converted=converted, total=converted.page_count, limits=limits
            )
        if self._chunking is not None and kind not in _TRANSCRIPTS:
            yield from self._chunks(
                document=converted.document, selected_pages=converted.selected_pages, budget=budget
            )

    def _format_options(  # noqa: PLR0913 - Configuration for a selected conversion.
        self,
        *,
        kind: DocumentFormat,
        descriptor: FileDescriptor,
        docling: _Docling,
        limits: ProcessingLimits,
        payload: bytes,
        tables: list[ParsedTable],
        coverage: list[CoverageUnit],
    ) -> object | None:
        if kind is DocumentFormat.PDF:
            return self._pdf_options(docling=docling, timeout=limits.parse_timeout_seconds)
        if kind in (DocumentFormat.IMAGE, DocumentFormat.METS_GBS):
            return self._visual_options(kind=kind, timeout=limits.parse_timeout_seconds)
        if kind in (DocumentFormat.XLSX, DocumentFormat.XLS):
            if kind is DocumentFormat.XLSX:
                try:
                    check_workbook(raw=payload, limits=limits)
                except (BadZipFile, ValueError, SyntaxError):
                    raise SourceReadError(message="Supply a valid Excel workbook.") from None
            return excel_options(
                sheets=descriptor.sheets if isinstance(descriptor, Excel) else None,
                header_row=descriptor.header_row if isinstance(descriptor, Excel) else 1,
                limits=limits,
                tables=tables,
                coverage=coverage,
            )
        if kind in (DocumentFormat.AUDIO, DocumentFormat.VIDEO, DocumentFormat.XML_XBRL):
            return (
                _xbrl_options(taxonomy=self._xbrl_taxonomy_path)
                if kind is DocumentFormat.XML_XBRL
                else _media_options(
                    checkpoint=self._asr_model_path, timeout=limits.parse_timeout_seconds
                )
            )
        if isinstance(descriptor, Document) and kind is DocumentFormat.EBCDIC:
            return _ebcdic_options(descriptor=descriptor)
        return None

    def _visual_options(self, *, kind: DocumentFormat, timeout: int | None) -> object:
        if kind is DocumentFormat.IMAGE and not self._ocr:
            raise MissingCapabilityError(
                message="Configure local Docling layout and OCR assets for images."
            )
        from docling.datamodel.pipeline_options import PdfPipelineOptions  # noqa: PLC0415
        from docling.document_converter import ImageFormatOption, MetsGbsFormatOption  # noqa: PLC0415

        options = self._layout_options(timeout=timeout)
        if not isinstance(options, PdfPipelineOptions):
            raise MissingCapabilityError(message=_MISSING_EXTRA)
        if kind is DocumentFormat.METS_GBS:
            return MetsGbsFormatOption(pipeline_options=options)
        return ImageFormatOption(pipeline_options=options)
