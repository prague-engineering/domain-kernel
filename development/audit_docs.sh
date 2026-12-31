#!/usr/bin/env bash
# Keep the raw audit visible. Accept only the reviewed docs minimatch findings.
# Reason: issue #167 tracks the minimatch update after the seven-day cooldown.
# All three moderate entries expire at 2027-01-30 00:00 UTC.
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
f04fbcb8d5295c686bf18475838b0aeb091927fd21c589b49efd719c3c03df00  pnpm-lock.yaml
e6ad3d36fcef5ef473e55a25b5ef58ba4f6aa517072ab878538a3b43a19716b3  package.json
f6ba4236508cf0ed21602a3b1f4a6674ccc2b6fd6eeef0cad9b3e5ef198ea3d6  apps/docs/package.json
674d70bf53fab15b59c97e94c63ec373f93156ecfaff0ed0ae5edea095700174  pnpm-workspace.yaml
HASHES
}

advisory=GHSA-p9q2-3w37-w9wr
extra=GHSA-69rp-mmxg-f33g

# Accept the original report or the complete pair of additional entries.
reviewed_report() {
  jq -ser --arg id "$advisory" --arg extra "$extra" '
    def counts($n):
      .metadata.vulnerabilities == {"info":0,"low":0,"moderate":$n,"high":0,"critical":0};
    def entry($number; $ghsa; $name; $version; $affected; $fixed; $paths):
      .advisories[$number | tostring] |
      .id == $number and .github_advisory_id == $ghsa and .module_name == $name and
      .severity == "moderate" and .vulnerable_versions == $affected and
      .patched_versions == $fixed and (.findings | type == "array" and length == 1) and
      (.findings[0] | .version == $version and .dev == true and .optional == false and
        .bundled == false and (.paths | type == "array" and sort == $paths));
    select(length == 1) | .[0] | select(keys == ["advisories", "metadata"]) |
    (.advisories["1255162"].findings[0].paths | sort) as $paths |
    select($paths | length == 65 and (unique | length == 65) and
      all(.[]; startswith("apps__docs>eslint>") or startswith("apps__docs>eslint-config-next>")) and
      all(.[]; endswith(">minimatch"))) |
    select(entry(1255162; $id; "minimatch"; "11.0.22"; ">=11.0.0 <11.0.25"; ">=11.0.25"; $paths)) |
    if counts(1) and (.advisories | keys == ["1255162"]) then "original"
    elif counts(3) and (.advisories | keys == ["1255162","1255222","1255223"]) and
      entry(1255223; $extra; "minimatch"; "11.0.22"; ">=11.0.0 <=11.0.22"; ">=11.0.23"; $paths) and
      entry(1255222; $extra; "@isaacs/nonrecursive-glob-match"; "1.1.10"; ">=1.0.1 <=1.1.10";
        ">=1.1.11"; ($paths | map(. + ">@isaacs/nonrecursive-glob-match")))
    then "combined" else false end
  ' <<< "$report"
}

reviewed_paths() {
  local digest
  # Hash the sorted JSON array, including its final newline, independent of pnpm path order.
  digest=$(jq -c '.advisories["1255162"].findings[0].paths | sort' <<< "$report" | shasum -a 256) &&
  [[ "${digest%% *}" == d1c1b2746366fe3205184f975edb0257451e137d8ee388353f3b2075dd4102f5 ]]
}

extra_eligible() {
  [[ "$scope" == combined ]] || return 1
  curl -fsS --max-time 30 'https://registry.npmjs.org/@isaacs%2fnonrecursive-glob-match' |
    jq -se 'length == 1 and .[0]."dist-tags".latest == "1.1.14" and
      .[0].time["1.1.11"] == "2026-12-25T00:32:55.374Z"' > /dev/null &&
  curl -fsS --max-time 30 "https://api.osv.dev/v1/vulns/$extra" |
    jq -se --arg id "$extra" 'length == 1 and (.[0] |
      .id == $id and .withdrawn == null and .modified == "2026-12-31T00:45:47.190020467Z" and
      [.affected[] | [.package.ecosystem, .package.name, .ranges]] == [
        ["npm","minimatch",[{"type":"SEMVER","events":[{"introduced":"11.0.0"},{"fixed":"11.0.23"}]}]],
        ["npm","@isaacs/nonrecursive-glob-match",[{"type":"SEMVER","events":[{"introduced":"1.0.1"},{"fixed":"1.1.11"}]}]]
      ])' > /dev/null
}

if reviewed_inputs &&
   scope=$(reviewed_report) &&
   reviewed_paths &&
   curl -fsS --max-time 30 https://registry.npmjs.org/minimatch |
     jq -se --arg scope "$scope" 'length == 1 and .[0]."dist-tags".latest == "11.0.31" and
       .[0].time["11.0.25"] == "2026-12-25T21:29:13.651Z" and
       ($scope == "original" or .[0].time["11.0.23"] == "2026-12-25T00:35:59.577Z")' > /dev/null &&
   curl -fsS --max-time 30 "https://api.osv.dev/v1/vulns/$advisory" |
     jq -se --arg id "$advisory" 'length == 1 and (.[0] |
       .id == $id and .withdrawn == null and .modified == "2026-12-30T00:45:46.662424028Z" and
       [.affected[].package | [.ecosystem, .name]] == [["npm","minimatch"]] and
       [.affected[].ranges[]] == [{"type":"SEMVER","events":[{"introduced":"11.0.0"},{"fixed":"11.0.25"}]}])
     ' > /dev/null &&
   { [[ "$scope" == original ]] || extra_eligible; } &&
   now=$(date -u +%s) && [[ "$now" =~ ^[0-9]{10}$ && "$now" < 1801267200 ]]; then
  echo "::notice::Accept $advisory only for docs minimatch 11.0.22 until 2027-01-30 00:00 UTC. See issue #167."
  if [[ "$scope" == combined ]]; then
    echo "::notice::Accept $extra only for docs minimatch 11.0.22 and @isaacs/nonrecursive-glob-match 1.1.10 until 2027-01-30 00:00 UTC. See issue #167."
  fi
else
  exit "$status"
fi
