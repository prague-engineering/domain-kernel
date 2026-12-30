# Document discovery benchmark

[Pydantic Evals](https://pydantic.dev/docs/ai/evals/) runs the offline checks
over saved discovery records. Install the locked maintainer dependencies with
`uv sync --locked --extra documents --extra ontology`. The library is required
for evaluation. Reading the evidence rows needs only the SDK and benchmark
record types. Keep the evaluator offline and separate from capture.

## Diagnose a changed meaning

Follow the [reader diagnostic procedure](../docs/evidence/reader-diagnostics.md)
to exercise both procurement paths with a synthetic freight page, inspect
the first and later losses, or reread saved rows. The commands have no live
inference option. Keep the study protocol and private answer key outside
both readers.

## Replay the v23 archive

Reconcile the [published scorecard](../docs/evidence/discovery-v23.md)
with `uv run --locked --no-sync python -m benchmarks.diagnostics scorecard`.
Use the [isolated miniature](../docs/evidence/reader-diagnostics.md#check-the-historical-reader)
for historical decoder checks. The old `pnpm benchmark` launcher expects a
private script. Do not execute code from a study bundle.

## EU procurement

After preparing the environment as shown above, list the commands:

```sh
uv run --locked --no-sync python -m benchmarks.procurement --help
uv run --locked --no-sync python -m benchmarks.procurement validate --inputs-only
```

The workspace defaults to `local/benchmarks/procurement`. Use `--root` on a
subcommand to select a different workspace.

| Subcommand | Purpose |
|---|---|
| `prepare --root PATH` | Select development and locked packets from local candidate captures and write a draft key. Use a new workspace to protect frozen captures. |
| `validate --inputs-only` | Verify local source captures and the pinned reference ontology. Omit `--inputs-only` to also require and validate an independently reviewed key. |
| `submit --output PATH --submission FILE` | Import an existing submission for scoring without running discovery. |
| `evaluate --output PATH --judgments FILE` | Check the frozen manifests and the submitted reviews, then write a native Pydantic Evals table to `PATH/evaluation.json`. |

The four commands above work offline. Run `evaluate` in a network-disabled
environment without telemetry exporters. Use the same private directory
as `submit`. Missing outputs and pending judgments remain in the assigned
inventory. Keep review votes separate from SDK credit. The SDK checks each
mapped claim against the frozen meaning and source anchors. Inspect
`unmapped.*` counts when the key or mapping cannot support a score. A
suffix such as `p3` identifies the third blind proposal and `t3` the
third key entry. Neither exposes the original identifier. An unscored
extension leaves independent required recovery available. Mappings,
clarifications and executable graph checks retain their own counts.

`evaluate_procurement` returns the validated Pydantic Evals `TableResult`.
The full framework report, evaluator reasons and case metadata stay
internal. Reader operations can fail even when evaluation succeeds.

The single-packet `smoke` command sends live requests and can incur charges.
It needs separate approval. The [capture operation](procurement_run.py)
retains the compact and direct paths and the shared local draft.

Keep prepared originals, scoring keys and usage receipts outside source control.
See the [evaluation methodology](../docs/evidence/discovery-benchmark-methodology.md)
for independent review, holdout and reporting requirements.
