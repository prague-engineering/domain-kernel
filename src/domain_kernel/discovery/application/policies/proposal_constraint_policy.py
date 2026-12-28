"""Bound declared constraint languages without interpreting their business semantics."""

from __future__ import annotations

import re
from keyword import iskeyword
from typing import TYPE_CHECKING

from domain_kernel.discovery.application.policies.proposal_schema_policy import ProposalSchemaPolicy
from domain_kernel.discovery.domain.errors.proposal_validation_error import ProposalValidationError
from domain_kernel.modeling.application.errors.missing_dependency_error import (
    MissingDependencyError,
)
from domain_kernel.modeling.application.shacl_shapes import SHACL_CORE_PREDICATES
from domain_kernel.modeling.domain.rdf_graphs import RDF, SH
from domain_kernel.ontologies import load_ontology
from domain_kernel.shared.diagnostics.issue import Issue
from domain_kernel.shared.domain.enums.constraint_language import ConstraintLanguage
from domain_kernel.shared.domain.enums.ontology_syntax import OntologySyntax
from domain_kernel.shared.domain.value_objects.acceptance_check_definition import (
    AcceptanceCheckDefinition,
)
from domain_kernel.shared.domain.value_objects.business_decision_definition import (
    BusinessDecisionDefinition,
)
from domain_kernel.shared.domain.value_objects.concept_definition import ConceptDefinition
from domain_kernel.shared.domain.value_objects.iri import Iri
from domain_kernel.shared.domain.value_objects.ontology_document import OntologyDocument
from domain_kernel.shared.domain.value_objects.ontology_document_pin import OntologyDocumentPin
from domain_kernel.shared.domain.value_objects.ontology_limits import OntologyLimits
from domain_kernel.shared.domain.value_objects.process_definition import ProcessDefinition
from domain_kernel.shared.domain.value_objects.rule_definition import RuleDefinition
from domain_kernel.shared.domain.value_objects.structured_value_definition import (
    StructuredValueDefinition,
)
from domain_kernel.shared.errors.domain_kernel_error import DomainKernelError
from domain_kernel.shared.errors.unsupported_capability_error import UnsupportedCapabilityError
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from domain_kernel.discovery.domain.value_objects.proposal_batch import ProposalBatch
    from domain_kernel.shared.domain.types.definition_body import DefinitionBody
    from domain_kernel.shared.domain.value_objects.constraint_definition import ConstraintDefinition
    from domain_kernel.shared.identifiers.content_hash import ContentHash

type _Path = tuple[str | int, ...]
_MAX_EXPRESSION = 65536
_MAX_SHAPES = 8
_CODE = re.compile(
    r"""
    (?:^|;)[ \t]*(?:\x60{3}|\#!|@|(?:async|def|class|assert|del|from|global|
        nonlocal|pass|continue|break|raise|try|with|while)\b)
    | \b__\w+__ | := | \x00 | \\\n | (?<![=<>!])=(?!=)
    | \blambda\b | \b(?i:f|fr|rf|t|tr|rt)['"]
    | (?:^|;)[ \t]*(?:if|for|match|case)\b[^\n;]*:
    | (?:^|;)[ \t]*[^\W\d]\w*(?:[ \t]*(?:\.[ \t]*\w+|\[[^\[\]\n]*\]))*
        [ \t]*:[ \t]*\w+(?:\.\w+)*[ \t]*(?:$|[;#|\[])
    """,
    re.MULTILINE | re.VERBOSE,
)
_STATEMENT = re.compile(r"(?m)(?:^|;)[ \t]*(?:return|import)\b(?:[ \t]+(\w+)[ \t]+(\w+))?")
_TEXT_TOKEN = re.compile(r"\w+|[^\s]")
_ALLOWED = SHACL_CORE_PREDICATES | {f"{RDF}first", f"{RDF}rest", f"{RDF}type"}


class ProposalConstraintPolicy:
    """Identify pending obligations and validate only their bounded, declarative profile."""

    @classmethod
    def obligations(
        cls, *, batch: ProposalBatch, verified: tuple[ContentHash, ...] | None = None
    ) -> tuple[Issue, ...]:
        """Retain obligations separately from a successful structural check."""
        return cls.check_bodies(
            bodies=tuple(p.content.body for p in batch.proposals), verified=verified
        )

    @classmethod
    def shapes(cls, *, bodies: Sequence[DefinitionBody]) -> tuple[ContentHash, ...]:
        """Identify exact shape bytes approved earlier by the isolated capture parser."""
        return tuple(
            Hashing.hash_bytes(content=text.encode())
            for body in bodies
            for _, language, text in cls._expressions(body=body)
            if language is ConstraintLanguage.SHACL
        )

    @classmethod
    def check_bodies(
        cls, *, bodies: Sequence[DefinitionBody], verified: tuple[ContentHash, ...] | None
    ) -> tuple[Issue, ...]:
        """Check inert declarations locally. A transaction cannot invoke a parser process."""
        pending: list[Issue] = []
        shapes = 0
        for index, body in enumerate(bodies):
            path = ("proposals", index, "content", "body")
            for suffix, language, text in cls._expressions(body=body):
                location = (*path, *suffix)
                shapes += int(language is ConstraintLanguage.SHACL)
                try:
                    if language is ConstraintLanguage.SHACL and verified is not None:
                        cls._verified_shape(text=text, shapes=shapes, verified=verified)
                    else:
                        cls._expression(language=language, text=text, shapes=shapes)
                except (MissingDependencyError, UnsupportedCapabilityError):
                    raise ProposalValidationError(
                        issue=Issue(
                            code="unsupported_constraint_profile",
                            path=location,
                            message="Enable the required validator and reinspect the declaration.",
                        )
                    ) from None
                except (ValueError, TypeError, ArithmeticError, DomainKernelError, RecursionError):
                    raise ProposalValidationError(
                        issue=Issue(
                            code="unsafe_constraint",
                            path=location,
                            message="Supply bounded, inert text, local JSON Schema or SHACL Core.",
                        )
                    ) from None
                pending.append(
                    Issue(
                        code="unqualified_obligation",
                        path=location,
                        message="Review or validate this obligation independently.",
                    )
                )
        return tuple(pending)

    @staticmethod
    def _verified_shape(*, text: str, shapes: int, verified: tuple[ContentHash, ...]) -> None:
        """Only reuse the same inert bytes checked at the original capture."""
        if shapes > _MAX_SHAPES or Hashing.hash_bytes(content=text.encode()) not in verified:
            raise UnsupportedCapabilityError

    @classmethod
    def _expression(cls, *, language: ConstraintLanguage, text: str, shapes: int) -> None:
        """Bound each expression and the number of parser calls per batch."""
        if shapes > _MAX_SHAPES or len(text.encode()) > _MAX_EXPRESSION:
            raise ValueError
        if language is ConstraintLanguage.JSON_SCHEMA:
            ProposalSchemaPolicy.check(text=text)
        elif language is ConstraintLanguage.SHACL:
            cls._shacl(payload=text.encode())
        else:
            cls._text(text=text)

    @staticmethod
    def _text(*, text: str) -> None:
        """Check a bounded inert profile without compiling even malformed prose.

        Reporting a parser SyntaxError can open a source filename. Use only in-memory
        lexical checks for statements, calls and interpolation. Keep ordinary prose
        such as 'An order (PO) needs approval' and simple comparisons available.
        """
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        if _CODE.search(normalized):
            raise ValueError
        # Two adjacent ordinary names distinguish "import duties apply" from
        # "import duties as fees" and "return rejected invoices" from "return rejected".
        for statement in _STATEMENT.finditer(normalized):
            if not all(
                word.isidentifier() and not iskeyword(word) for word in statement.groups("")
            ):
                raise ValueError
        ProposalConstraintPolicy._operands(text=normalized)

    @staticmethod
    def _operands(*, text: str) -> None:
        """Track nested call and comprehension operands across physical lines."""
        depth = 0
        comprehension = 0
        previous = ""
        for line in text.splitlines():
            # Adjacent prose words cannot straddle a statement boundary.
            before = ""
            previous = previous if depth else ""
            for token in _TEXT_TOKEN.finditer(line):
                word = token.group()
                if word in {"await", "yield"} and (
                    not previous.isidentifier() or iskeyword(previous)
                ):
                    raise ValueError
                if word == "(" and previous:
                    ProposalConstraintPolicy._parenthesis(
                        previous=previous,
                        before=before,
                        spaced=token.start() > 0 and line[token.start() - 1].isspace(),
                    )
                if word in {"(", "[", "{"}:
                    depth += 1
                elif word in {")", "]", "}"}:
                    depth = max(0, depth - 1)
                    if depth < comprehension:
                        comprehension = 0
                elif word == "for" and depth:
                    comprehension = depth
                elif (comprehension and word == "in") or (depth and word == "#"):
                    raise ValueError
                before, previous = previous, word

    @staticmethod
    def _parenthesis(*, previous: str, before: str, spaced: bool) -> None:
        """Allow prose abbreviations, but reject callable operands and identifier suffixes."""
        if previous in {")", "]", "}", "'", '"', ".", "None", "True", "False"}:
            raise ValueError
        # A combining mark can continue an identifier without starting one.
        if not previous.isidentifier():
            if ("_" + previous).isidentifier():
                raise ValueError
            return
        if not iskeyword(previous) and not (
            spaced and before.isidentifier() and not iskeyword(before)
        ):
            raise ValueError

    @staticmethod
    def _expressions(*, body: DefinitionBody) -> Iterator[tuple[_Path, ConstraintLanguage, str]]:
        """Visit the closed set of authored expressions and acceptance obligations."""
        if isinstance(body, RuleDefinition):
            yield from ProposalConstraintPolicy._constraints(items=tuple(body.constraints), path=())
            yield ("statement",), ConstraintLanguage.TEXT, body.statement
        elif isinstance(body, (ConceptDefinition, StructuredValueDefinition)):
            for index, attribute in enumerate(body.attributes):
                yield from ProposalConstraintPolicy._constraints(
                    items=tuple(attribute.constraints), path=("attributes", index)
                )
        elif isinstance(body, (BusinessDecisionDefinition, ProcessDefinition)):
            for index, condition in enumerate(body.conditions):
                yield (
                    ("conditions", index, "expression"),
                    ConstraintLanguage.TEXT,
                    condition.expression,
                )
        elif isinstance(body, AcceptanceCheckDefinition):
            yield ("statement",), ConstraintLanguage.TEXT, body.statement.value

    @staticmethod
    def _constraints(
        *, items: tuple[ConstraintDefinition, ...], path: _Path
    ) -> Iterator[tuple[_Path, ConstraintLanguage, str]]:
        """Keep exact owner and ordered field positions in diagnostics."""
        for index, entry in enumerate(items):
            yield (*path, "constraints", index), entry.language, entry.expression

    @staticmethod
    def _shacl(*, payload: bytes) -> None:
        """Parse one in-memory Turtle document. Never supply a resolver or run a shape."""
        pin = OntologyDocumentPin(
            document_iri=Iri(value="https://example.invalid/proposal/"),
            content_hash=Hashing.hash_bytes(content=payload),
        )
        closure = load_ontology(
            document=OntologyDocument(pin=pin, syntax=OntologySyntax.TURTLE, payload=payload),
            limits=OntologyLimits(
                max_bytes=_MAX_EXPRESSION, max_documents=1, max_statements=1024, timeout_ms=2500
            ),
        )
        rows = closure.documents[0].statements
        if not rows or closure.imports or closure.contexts:
            raise ValueError
        for row in rows:
            if row.predicate.value not in _ALLOWED:
                raise ValueError
            if row.predicate.value == f"{RDF}type" and row.object not in (
                Iri(value=f"{SH}NodeShape"),
                Iri(value=f"{SH}PropertyShape"),
            ):
                raise ValueError
