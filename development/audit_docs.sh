#!/usr/bin/env bash
# Keep the raw audit visible. Accept only the reviewed docs tooling during the
# seven-day cooldown for minimatch 11.0.25, until 2027-01-01 21:29:13 UTC.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/audit_scope.sh"

status=0
report=$(unset GH_TOKEN; pnpm --silent run audit:docs --json) || status=$?
printf '%s\n' "$report"
if (( status != 1 )) || ! approved_scope; then
  exit "$status"
fi

# Bind the SDK version, workspace manifests, policy and the entire locked graph.
reviewed_inputs() {
  shasum -a 256 -c <<'HASHES'
1e23c34bacfec398ca7c1731ae5e3e8fe0189df6d678ddea76a471f745830d75  pnpm-lock.yaml
e6ad3d36fcef5ef473e55a25b5ef58ba4f6aa517072ab878538a3b43a19716b3  package.json
f6ba4236508cf0ed21602a3b1f4a6674ccc2b6fd6eeef0cad9b3e5ef198ea3d6  apps/docs/package.json
af3d5a3125d5a64084488aa130df256521828c44baa9ad34103689494857f390  pnpm-workspace.yaml
0f8f31a759a7e84e2fc2f9b03b543d88d652fba6639b59f1b29ec55fad93ffd9  pyproject.toml
HASHES
}

advisory=GHSA-p9q2-3w37-w9wr
if now=$(date -u +%s) && [[ "$now" =~ ^[0-9]{10}$ && "$now" < 1798838953 ]] &&
   reviewed_inputs &&
   jq -se --arg id "$advisory" '
     length == 1 and (.[0] |
       keys == ["advisories", "metadata"] and
       .metadata.vulnerabilities == {"info":0,"low":0,"moderate":1,"high":0,"critical":0} and
       (.advisories | keys == ["1255162"]) and
       (.advisories["1255162"] |
         .id == 1255162 and .github_advisory_id == $id and .module_name == "minimatch" and
         .severity == "moderate" and .vulnerable_versions == ">=11.0.0 <11.0.25" and
         .patched_versions == ">=11.0.25" and (.findings | length == 1) and
         (.findings[0] |
           .version == "11.0.10" and .dev == true and .optional == false and .bundled == false and
           (.paths | length == 65 and (unique | length == 65) and
             all(.[]; startswith("apps__docs>eslint>") or startswith("apps__docs>eslint-config-next>")) and
             all(.[]; endswith(">minimatch"))))))
   ' <<< "$report" > /dev/null &&
   curl -fsS --max-time 30 https://registry.npmjs.org/minimatch |
     jq -se 'length == 1 and .[0]."dist-tags".latest == "11.0.31" and
       .[0].time["11.0.25"] == "2026-12-25T21:29:13.651Z"' > /dev/null &&
   curl -fsS --max-time 30 "https://api.osv.dev/v1/vulns/$advisory" |
     jq -se --arg id "$advisory" 'length == 1 and (.[0] |
       .id == $id and .withdrawn == null and .modified == "2026-12-30T00:45:46.662424028Z" and
       [.affected[].package | [.ecosystem, .name]] == [["npm","minimatch"]] and
       [.affected[].ranges[]] == [{"type":"SEMVER","events":[{"introduced":"11.0.0"},{"fixed":"11.0.25"}]}])
     ' > /dev/null; then
  echo "::notice::PR #170 accepts $advisory only for docs minimatch 11.0.10 until 2027-01-01 21:29:13 UTC."
else
  exit "$status"
fi
