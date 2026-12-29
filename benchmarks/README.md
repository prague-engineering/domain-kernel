# Document discovery benchmark

This repository maintains its own evaluation of document discovery. The European
Union procurement notices are source documents for our corpus and rubric, not
an external scoring suite.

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
| `score --output PATH --judgments FILE` | Score a saved campaign against its frozen manifests and reviewer judgments. |

These commands work offline. `run` and `smoke` are separate live commands and
can incur provider charges. The live runner uses `Model.discover()` and can
collect a matched direct-provider control. The local draft and late reference
comparisons share one discovery run.

Keep prepared originals, scoring keys and usage receipts outside source control.
See the [evaluation methodology](../docs/evidence/discovery-benchmark-methodology.md)
for independent review, holdout and reporting requirements.
