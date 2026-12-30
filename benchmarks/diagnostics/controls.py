"""Fixed-context synthetic checkpoints. These are stipulated inputs, never SDK telemetry."""

from __future__ import annotations

from benchmarks.diagnostics.trace import INVENTORY, Bundle, Key, Reading, Stage, Trace, fingerprint

# Independent consumer contract for the miniature. Preserve role, condition and exclusion.
PAGE = (
    "Quote Q7 estimates USD 80 for freight. Invoice I9 charges USD 95. "
    "Collect on delivery except on holidays. No fuel levy. Carrier identity is disputed."
)
EXPECTED = ("quote:80", "invoice:95", "except holiday", "no levy", "carrier unknown")
REVERSED = ("quote:95", "invoice:80", *EXPECTED[2:])
DROPPED = (*EXPECTED[:2], *EXPECTED[3:])
SUBJECT = "d8c5b0a7f4d531e522f4e60a8a7aafa239207e25f152e92a3a905bac3628a251"


def control(
    *, variant: str, changes: dict[Stage, tuple[str, ...] | None], failure: Stage | None = None
) -> Trace:
    """Replace only stipulated values. A missing value leaves a gap in attribution."""
    key = Key(
        family="freight",
        variant=variant,
        source=fingerprint(PAGE.encode()),
        parser=fingerprint(b"utf8-lines-v1"),
        capture=fingerprint(PAGE.encode()),
        question="charge-and-exceptions",
        arm="open",
        profile="synthetic-records-v1",
        run="fixed-1",
        observable="roles, conditions and exclusions",
        origin="synthetic",
    )
    readings = {
        stage: Reading(
            value=value,
            evidence=f"stipulated {stage} record",
            elapsed_ns=None,
            failure="rejected unissued example" if failure == stage else None,
        )
        for stage in Stage
        if (value := changes.get(stage, EXPECTED)) is not None
    }
    return Trace.collect(
        key=key,
        expected=EXPECTED,
        readings=readings,
        grounded_gap=None
        if Stage.AUTOMATED not in readings or failure == Stage.AUTOMATED
        else True,
    )


def controls() -> Bundle:
    """Freeze the single-stage controls and multi-loss counterexamples for offline parity."""
    traces = (
        control(variant="positive", changes={}),
        control(variant="parse", changes={Stage.PARSED: EXPECTED[1:]}),
        control(variant="selection", changes={Stage.SELECTED: DROPPED}),
        control(
            variant="instructions",
            changes={Stage.ISSUED: (*EXPECTED, "quote and use only span IDs")},
        ),
        control(variant="draft", changes={Stage.RAW: REVERSED}),
        control(variant="normalization", changes={Stage.NORMALIZED: REVERSED}),
        control(variant="admission", changes={Stage.ADMITTED: EXPECTED[1:]}),
        control(variant="mapping", changes={Stage.RECONCILED: REVERSED}),
        control(variant="repair", changes={Stage.REPAIR: REVERSED}),
        control(
            variant="negative", changes={Stage.REVIEWED: (*EXPECTED[:3], "fuel fee", EXPECTED[-1])}
        ),
        control(
            variant="ambiguous", changes={Stage.REVIEWED: (*EXPECTED[:-1], "carrier confirmed")}
        ),
        control(variant="adjacent", changes={Stage.SELECTED: DROPPED, Stage.ISSUED: REVERSED}),
        control(variant="gap", changes={Stage.SELECTED: None, Stage.ISSUED: DROPPED}),
    )
    return Bundle(subject=SUBJECT, protocol=INVENTORY.digest(), traces=traces)
