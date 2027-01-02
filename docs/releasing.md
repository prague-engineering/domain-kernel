# Releasing Domain Kernel

This guide explains how to prepare, validate, and publish a Domain Kernel release through GitHub Actions.

Releases are built from protected Git tags and include reproducible Python distributions, CycloneDX Software Bills of Materials (SBOMs), checksums, and signed provenance attestations.

**Prerequisites**

- Python 3.13 and 3.14
- [uv](https://docs.astral.sh/uv/) 0.14.0
- GitHub CLI (`gh`) with the required repository permissions
- A POSIX-compatible shell

Run all commands from the repository root, using the development environment described in [CONTRIBUTING.md](../CONTRIBUTING.md).

> [!NOTE]
> A protected tag publishes a GitHub Release. The [first PyPI alpha](#first-pypi-alpha)
> has its own manual approval process and needs no tag.

## 1. Prepare the Release

Create a feature branch and update `project.version` in `pyproject.toml` to the intended release version.

For early development releases, use a prerelease version such as `0.1.0a1`.

Update the lockfile and synchronize your environment:

```sh
uv lock
uv sync --locked
```

Review and commit `pyproject.toml` and `uv.lock` together.

**Important:** Lockfile changes must be intentional and reviewed. CI and release jobs must never modify the lockfile. Keep unrelated dependency upgrades out of the release preparation unless explicitly included in the reviewed changes.

## 2. Run the Release Checks

Before merging, verify that the release passes all quality, security, and dependency checks.

```sh
uv lock --check
uv sync --locked
uv run --locked pre-commit run --all-files
uv run --locked pytest --cov --cov-report=term-missing
uv audit --locked
gh actions-lock --verify --no-narrow
```

These checks cover code quality, tests, dependency vulnerabilities, and GitHub Actions integrity.

The dependency audit includes all locked optional extras and development groups without requiring those packages to be installed.

Both `uv audit` and the GitHub Actions verification require network access. If necessary, install the pinned GitHub CLI extension following the [contributor instructions](../CONTRIBUTING.md#updating-github-actions).

### Verify Supported Python Versions

Repeat the Python quality checks, distribution builds, and wheel verification using both supported Python versions:

- Python 3.13: `UV_PYTHON=3.13`
- Python 3.14: `UV_PYTHON=3.14`

After testing, restore your default environment:

```sh
unset UV_PYTHON
uv sync --locked
```

The release workflow generates and validates SBOMs using Python 3.13.

## 3. Build and Verify the Distributions

### Check Build Reproducibility

Build the wheel and source distribution twice in separate directories, then compare the resulting files.

Use a fresh temporary directory to prevent artifacts from previous builds from affecting verification.

```sh
export SOURCE_DATE_EPOCH=0

release_check_dir="$(mktemp -d)"

uv build --no-sources --out-dir "$release_check_dir/dist"
uv build --no-sources --out-dir "$release_check_dir/rebuild"

for artifact in "$release_check_dir"/dist/*.whl "$release_check_dir"/dist/*.tar.gz; do
  cmp "$artifact" "$release_check_dir/rebuild/$(basename "$artifact")"
done
```

The build backend is pinned in `pyproject.toml`. By default, `uv build` builds the wheel from the source distribution.

Build the separate portable notebook archive twice from the paired notebook
files and checked-in evidence. The archive embeds the exact SDK version
and a file digest manifest.

```sh
uv run --locked python -m development.tour_distribution --out-dir "$release_check_dir/dist"
uv run --locked python -m development.tour_distribution --out-dir "$release_check_dir/rebuild"
for archive in "$release_check_dir"/dist/domain-kernel-tour-*.zip; do
  cmp "$archive" "$release_check_dir/rebuild/$(basename "$archive")"
done
```

With the disposable PostgreSQL DSN configured, run the locked matrix for both Python versions.
It checks the core wheel and sdist, each adapter with its prerequisites and the combined extras. The
consumer check uses a separate working directory, the built package's typing metadata and
an independently reloaded publication. The tour check unpacks the tested archive and runs
the notebook against that version's wheel in a fresh offline kernel.

```sh
for python_version in 3.13 3.14; do
  uv run --locked python -m development.package_checks --python "$python_version" \
    --wheel "$release_check_dir"/dist/*.whl --source "$release_check_dir"/dist/*.tar.gz
done
uv run --locked python -m development.package_checks --python 3.13 --resume \
  --wheel "$release_check_dir"/dist/*.whl --tour "$release_check_dir"/dist/domain-kernel-tour-*.zip
```

Configure optional inputs using the [tour setup](../examples/notebooks/README.md). The archive
contains the verified recipes and their provenance. The SDK wheel contains the typed runtime.

Matching artifacts confirm reproducibility for the current checkout and build environment.

Keep the same shell session for the remaining verification steps so that `$release_check_dir` remains available.

### Verify independent installations

The preceding matrix checks the versions in `uv.lock`. Its specialty and media
profiles also install `documents`. Keep that regression check. The independent
[installer](../development/consumer_install/installer.py) gives uv just the selected
artifact and extras in an empty environment outside the checkout. The host uses
the lock for verification tools and for comparing the result after resolution.

Use a clean Linux environment without Java, CPython 3.13 and 3.14, the pinned uv,
FFmpeg, and a disposable PostgreSQL database selected by `DK_TEST_POSTGRES_DSN`.
The locked SDK controls also require Bash, jq and sha256sum on the host.
If any is missing, the release preflight tests skip and control export fails.
Use the [CI container and service configuration](../.github/workflows/ci.yml)
for qualification. Allow installation access to PyPI and its file host, OSV
queries and the hash-verified `o200k_base` tokenizer vocabulary from
`openaipublic.blob.core.windows.net`. The examples use synthetic data.
They require no provider credentials, speech weights or live model requests.

Use the same build directory as above. Keep the checkout and inputs unchanged
between commands. Each interpreter has 17 installations. The final command
requires exactly 34 distinct Linux results and rejects a different revision,
digest, interpreter, resolver, missing observation or unsuccessful check.
Each installation uses its own empty uv cache. The SDK suite supplies the
mandatory negative controls for each interpreter. Save its JUnit report
outside the checkout. The controls command accepts multiple JUnit paths
when the suite is split into disjoint groups. Every input suite must record
the same checkout revision and interpreter at test time. Run the exporter
with that interpreter before changing the checkout. The exporter rejects
missing, repeated or mismatched identities.

```sh
reports="$release_check_dir/independent"
for python_version in 3.13 3.14; do
  uv run --locked --python "$python_version" --extra ontology --extra linkml \
    --extra documents --extra discovery-workflow --extra matching --extra s3 \
    --extra sharepoint --extra postgres pytest -m "not notebook" \
    --junitxml="$release_check_dir/sdk-$python_version.xml"
  uv run --locked --no-sync --python "$python_version" python -m development.consumer_install.controls \
    --junit "$release_check_dir/sdk-$python_version.xml" --output "$reports/$python_version"
  uv run --locked --no-sync --python "$python_version" python -m development.consumer_install run \
    --python "$python_version" --wheel "$release_check_dir"/dist/*.whl \
    --source "$release_check_dir"/dist/*.tar.gz --output "$reports"
done
uv run --locked python -m development.consumer_install verify \
  --wheel "$release_check_dir"/dist/*.whl --source "$release_check_dir"/dist/*.tar.gz \
  --reports "$reports"
```

To investigate a failure, add one or more `--row` arguments to `run` and
select a fresh `--output` location. For example, `--row documents+inference`
exercises Word ingestion, scripted extraction, the exact citation and
[offline recovery](../examples/notebooks/README.md#recover-a-staged-request-offline).
Preserve the failing report. After a correction rebuild the pair and repeat
affected checks in fresh environments. An interrupted or partial run cannot
qualify the candidate.

#### Profile coverage and limits

These are required checks for each interpreter. Read the corresponding
`<python>/<row>/result.json` for the tested candidate. A row is unverified
until its checks pass. See the [implementation evidence](evidence/dk1-002-installation.md)
for current results and outstanding qualification. The eleven single-extra
rows use wheels with exactly one requested extra.

| Row | Required behavior and limits |
| --- | --- |
| `core-wheel`, `core-sdist` | Typed SDK, provider-free recruitment quickstart, detached portable bundle and no optional integrations. Only core tests both formats. |
| `documents` | Supported Docling formats, chunks and tabular cases. Upstream MediaWiki support does not extend the SDK catalog. OCR and layout weights need separate provisioning. |
| `documents-specialty` | Resolve alone and import `odfdo`. Use the pair below for processing. |
| `documents-media` | Resolve alone and import `whisper`. Use the pair below for processing. |
| `inference` | Import LiteLLM and exercise local gateway contracts. Provider access and model quality remain untested. |
| `linkml` | LinkML projection with the installed runtime. |
| `matching` | Reconciliation with RapidFuzz. |
| `ontology` | RDF loading and projections with RDFLib and pySHACL. No Java, OwlStruct or SABRINA qualification. |
| `postgres` | Psycopg persistence and transaction cases on disposable PostgreSQL. SQLite stays built in. |
| `s3` | Versioned reads and conditional writes using the installed adapter and controlled responses. |
| `sharepoint` | Graph downloads, cancellation and credential handling against local responses. Neither remote adapter check uses a live tenant. |
| `discovery-workflow` | Empty compatibility extra. Exercise compact and staged discovery through the retained `LangGraphDiscoveryGateway` without external LangGraph. |
| `documents+documents-specialty` | Read a synthetic OpenDocument file with the base parser and extension. |
| `documents+documents-media` | Decode a WAV with Whisper and FFmpeg. Transcription is scripted. |
| `documents+inference` | Recover the signed-delivery policy and a fresh lookup checkpoint. Verify that pre-change keys are refused, including with the current SDK defaults. |
| `combined` | All eleven extras, applicable integration cases, both processing extensions and combined projections. |

Other combinations have no independent result here. Automated discovery,
[PostgreSQL](architecture/persistence-and-reliability.md) and
[similarity scoring](architecture/workspace-and-configuration.md) remain
experimental. The database requires operator-managed schema setup. Matching
provides suggestions for review. The [matrix](../development/consumer_install/matrix.py)
must match project, wheel and sdist metadata. Reconcile any extra change
before accepting the candidate.

#### Read the evidence

Read `commands.json`, `resolver.log`, `check.txt`, `freeze.txt`, `inventory.json`
and `origins.json` first. The installer records the graph and runs isolated
consumer journeys before adding the minimal test tools. Inspect `pristine.json`
for the exercised integrations and `media.txt` and `specialty.txt` for paired
processing and missing-prerequisite controls. The verifier rechecks the graph
and records the versions and import roots added by the test environment
in `harness.json`. SDK and runtime imports of those additions fail the
observation. Reconciliation checks the exact command order from creation
and the empty-environment probe through the final installed tests. The [case catalogue](../development/consumer_install/scenarios.toml)
lists the required parameter variants and controls independently of collection.
Inspect each interpreter's `controls.json` and each row's `cases.json`,
`cases.xml` and `isolation.txt`. The detached suite records its Python
version, installation path, profile, revision and wheel digest. Only
PostgreSQL-specific cases on SQLite have an expected exclusion. The Python
observer checks paths during import, code execution and shutdown. It records
process IDs and installation-specific command fingerprints, including the
recovery readers. It also checks connection attempts and worker launches.
Operating-system isolation remains the runner's responsibility.

`lock-diff.json` gives locked and installed versions in that order. The
verifier recomputes the comparison using the candidate lock. A different
compatible version can pass. `build.json` separates registry build requirements
from uv's built-in SDK backend. Reconcile every source build in `resolver.log` with
its metadata or build environment, requirements and installation summaries.
The final `DK build environments` record contains the distributions observed
in uv's isolated environments during the backend calls. Each environment
must agree with both static and dynamically requested tools. Missing or
unreadable observations block qualification. The built-in SDK backend is
recorded separately.

`ages.json` gives the UTC evaluation clock,
file names, registry hashes and timestamps. Compare them with the selected
PyPI records in `registry.json`. Unknown dates fail. Files must be at least seven days old.
The [#168 amendment](https://github.com/prague-engineering/domain-kernel/issues/168#issuecomment-8304494148)
temporarily admits only [verified Pillow 13.1.0 files](../development/consumer_install/pillow-13.1.0.txt)
in affected document installations. Each file returns to ordinary checks at
168 hours. An early report cannot be replayed after that point. The hard stop
is January 9, 2027 at 09:50 UTC. `audit.json` records dated OSV results for
runtime and build inventories. Any unresolved finding blocks qualification.

Keep #168 open. At January 9, 2027 09:49:29.430889 UTC, remove the static
Pillow cutoff from `pyproject.toml` so it cannot exclude future upgrades.
Regenerate the lock with uv and retire the list, temporary checks and
installer arguments together. Review the cleanup and confirm ordinary
age checks, strict audits and all fresh rows on main before closing #168.

Do not narrow a runtime
constraint without a reproducer. The existing `soupsieve>=4.0.0` minimum
covers Beautiful Soup dependencies of Docling and notebook conversion
([GHSA-mmhr-3c5m-f64f](https://github.com/advisories/GHSA-mmhr-3c5m-f64f),
[original correction](https://github.com/prague-engineering/domain-kernel/commit/6359df3)).
No constraint is needed merely because a compatible resolution differs from the lock.

Also run `uv audit --locked`, `pnpm install --frozen-lockfile`, `pnpm audit:docs`,
`gh actions-lock --verify --no-narrow` and `bash development/check_action_controls.sh`.
Use `uv run --locked --no-sync pytest -q tests/integration/discovery` in the
prepared SDK test environment. Independent review, a reader following the
setup instructions outside the checkout, and separate acceptance must cover
the same candidate before handing its inventory to #93. Repeat qualification
on the assembled release candidate under #99.

### Inspect the locked core wheel

Install the wheel and its hash-verified runtime dependencies into an isolated environment outside the source tree.

```sh
uv export --locked --no-dev --no-default-groups --no-emit-project --format requirements.txt --output-file "$release_check_dir/runtime-requirements.txt" > /dev/null

uv venv "$release_check_dir/wheel-env"

uv pip install \
  --python "$release_check_dir/wheel-env/bin/python" \
  --require-hashes \
  --requirements "$release_check_dir/runtime-requirements.txt"

uv pip install \
  --python "$release_check_dir/wheel-env/bin/python" \
  --no-deps \
  "$release_check_dir"/dist/*.whl
```

Verify that the installed package exposes its expected public API and includes the `py.typed` marker:

```sh
(
  cd "$release_check_dir"

  ./wheel-env/bin/python -I - <<'PY'
from importlib.resources import files

from domain_kernel import ModelId, ModelScope, ProjectId

scope = ModelScope(
    project_id=ProjectId(value="release-check"),
    model_id=ModelId(value="sales"),
)

assert scope.model_id.value == "sales"
assert files(anchor="domain_kernel").joinpath("py.typed").is_file()
PY
)
```

This verifies the installed distribution independently of the source checkout, using only runtime dependencies.

## 4. Generate and Validate the SBOMs

Each release includes two CycloneDX 1.5 dependency inventories:

| File | Contents |
|---|---|
| `sbom-core.cdx.json` | Core SDK runtime dependencies |
| `sbom-all-extras.cdx.json` | Core dependencies and all optional runtime extras |

Generate both inventories from the locked dependency graph:

```sh
uv export \
  --locked --no-dev --no-default-groups \
  --format cyclonedx1.5 \
  --output-file "$release_check_dir/dist/sbom-core.cdx.json" > /dev/null

uv export \
  --locked --no-dev --no-default-groups --all-extras \
  --format cyclonedx1.5 \
  --output-file "$release_check_dir/dist/sbom-all-extras.cdx.json" > /dev/null
```

Validate them against the official CycloneDX schema:

```sh
uv run --locked check-jsonschema \
  --schemafile https://cyclonedx.org/schema/bom-1.5.schema.json \
  "$release_check_dir"/dist/sbom-*.cdx.json
```

Schema validation requires network access and prevents publication if either inventory is invalid.

### SBOM Scope and Limitations

Both inventories describe the cross-platform dependency graph recorded in `uv.lock`, excluding development dependencies.

They do not inspect the built distributions or include external model weights, system libraries, or dependencies downloaded after installation.

The current exports include package identities, dependency relationships, and distribution hashes, but omit dependency licence and supplier metadata.

Because native SBOM export and dependency auditing are currently marked experimental by uv, CI uses a pinned, verified version and validates the generated inventories.

Schema validation does not establish CRA conformity or compliance with
SBOM minimum-elements guidance. Consuming applications should make an inventory
of their deployed environment, including system libraries, model assets, and
other application dependencies. See [security and compliance scope](../SECURITY.md).

> [!IMPORTANT]
> Do not commit generated SBOMs or local verification artifacts. The release workflow generates its own artifacts from the tagged commit.

### Verify downloaded release assets

Download the distributions, SBOMs, and `SHA256SUMS` for the same
[GitHub release](https://github.com/prague-engineering/domain-kernel/releases) into one
directory. Verify the checksum manifest's attestation, then check the files:

```sh
gh attestation verify SHA256SUMS --repo prague-engineering/domain-kernel
sha256sum --check SHA256SUMS
```

On macOS, use `shasum --algorithm 256 --check SHA256SUMS` for the second command.
Individual distributions and SBOMs can also be verified with `gh attestation verify`.
Attestations establish origin and integrity, not inventory completeness or the
absence of vulnerabilities.

## 5. Merge and Tag the Release

Once all checks pass, merge the release preparation pull request into `main`.

Update your local checkout:

```sh
git switch main
git pull --ff-only
```

Confirm that the lockfile is valid and the checkout contains the intended release version and commit:

```sh
uv lock --check
uv version --locked --short
git log -1 --oneline
```

### Create the Release Tag

Create an annotated tag matching the package version:

```sh
release_tag="v$(uv version --locked --short)"

git tag -a "$release_tag" -m "Release $release_tag"
git push origin "$release_tag"
```

Pushing the tag triggers the GitHub Release workflow.

**Tag protection:** Only maintainers can create `v*` tags. Repository rules prevent existing tags from being moved or deleted, and CI rejects tags that do not match `project.version`.

See [Repository Security Settings](../.github/security-settings.md) for details.

## 6. Automated Release Publication

The [GitHub Actions workflow](../.github/workflows/ci.yml) runs for pull requests targeting `main`, pushes to `main`, and `v*` tags.

For tagged releases, publication begins only after the required checks succeed:

1. GitHub Actions lock verification
2. Python 3.13 and 3.14 quality checks
3. Dependency vulnerability audit
4. Distribution and SBOM validation

The release job then retrieves the validated artifacts from the Python 3.13 job.

### Published Artifacts

Each successful release contains:

| Artifact | Purpose |
|---|---|
| Python wheel (`.whl`) | Installable SDK distribution |
| Source distribution (`.tar.gz`) | Source package |
| Developer tour (`.zip`) | Paired notebook, executed offline guide, recipes and evidence |
| `sbom-core.cdx.json` | Core runtime dependency inventory |
| `sbom-all-extras.cdx.json` | Complete optional runtime dependency inventory |
| `SHA256SUMS` | Checksums for the five artifacts above |

The workflow also generates signed GitHub provenance attestations for all six files.

### Publication and Security

The workflow creates a draft GitHub Release, uploads the artifacts, and publishes it once the required operations succeed.

- Alpha, beta, release-candidate, and development versions are automatically marked as prereleases.
- Attestation failures prevent publication.
- Upload failures leave the release in draft state.
- Existing published releases are never overwritten automatically.

The GitHub Release job receives the following permissions:

- `contents: write`
- `id-token: write`
- `attestations: write`

Provenance signing uses GitHub's OIDC identity and short-lived tokens, without storing a dedicated signing key.

## First PyPI alpha

The [PyPI workflow](../.github/workflows/publish-pypi.yml) promotes only the
wheel and source distribution for `domain-kernel` version `0.1.0a1`.
It uses the exact files tested by the Python 3.13 CI job. The workflow never
rebuilds the package or runs project code with publishing credentials.

1. Confirm the PyPI GitHub publisher for `domain-kernel` names
   `prague-engineering/domain-kernel`, workflow `publish-pypi.yml` and environment
   `pypi`. Require a release reviewer in that GitHub environment and restrict
   deployments to the `main` branch. A pending publisher does not reserve the name.
2. After merging, wait for a successful **CI** push run on the current `main`
   commit. Copy the numeric run ID from the Actions URL. The `pypi-candidate`
   artifact lasts seven days. A failed, canceled or superseded run cannot publish.
3. Under **Actions → Publish Domain Kernel to PyPI → Run workflow**, select
   `main`, enter the CI run ID and leave **publish** unchecked. This rehearsal
   reports the commit and both SHA-256 digests. The publish job must be skipped.
4. Independently rebuild from the clean commit using the steps in section 3.
   Compare both hashes with the rehearsal, check the installed distributions,
   and confirm the release and security checks passed. Record the approved
   commit, version, reviewer and file digests. Resolve any discrepancy first.
5. Start a new run on `main` with that CI run ID, **publish** checked,
   `source_sha` set to the full commit SHA and both lowercase SHA-256 values
   in `wheel_sha256` and `sdist_sha256`. Compare the summary with the approval
   record before approving the `pypi` deployment. The job rechecks the branch,
   successful CI run and both files after approval. Changes require a fresh run.
6. Confirm ownership and the active publisher on PyPI. Download the two files
   from [PyPI](https://pypi.org/project/domain-kernel/0.1.0a1/#files), compare
   their SHA-256 digests with the approved record and test fresh installations.
   If only one file arrived, stop and inspect the uploaded bytes before deciding
   how to recover. Never replace published files or retry a deployment blindly.

Only the PyPI publication job in this workflow receives `id-token: write`.
It uses GitHub OIDC and uv Trusted Publishing without a stored PyPI token.
Later versions require a reviewed change to the expected filenames and version.

## 7. Verify the Published Release

After the workflow completes:

1. Confirm that all required GitHub Actions jobs succeeded.
2. Open the published release in [GitHub Releases](https://github.com/prague-engineering/domain-kernel/releases).
3. Confirm that all five expected artifacts are present.
4. Verify the published provenance attestations and checksums.

Download the release files into the same directory, then run:

```sh
gh attestation verify SHA256SUMS --repo prague-engineering/domain-kernel
sha256sum --check SHA256SUMS
```

On macOS, replace the second command with:

```sh
shasum --algorithm 256 --check SHA256SUMS
```

Individual distributions and SBOMs can also be verified using `gh attestation verify`.

> [!NOTE]
> Provenance attestations establish artifact origin and integrity. They do not guarantee that an SBOM is complete or that its dependencies are free from vulnerabilities.

### Handling Release Failures

If publication fails, inspect the failing workflow job and any existing draft release before retrying.

Do not move protected tags or overwrite published artifacts as a routine recovery procedure. Investigate the failure and determine the appropriate corrective action before attempting publication again.

## Documentation publication

Documentation is published independently of Python releases. Ordinary pushes,
pull requests, schedules and release tags never deploy the website. Follow
[Documentation development and publication](documentation.md) to request a manual
publication from `main`, verify its result or recover a faulty publication.
