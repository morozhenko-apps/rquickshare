#!/usr/bin/env bash
# Read-only native acceptance from the exact published annotated tag.
set -Eeuo pipefail
[[ $# == 6 ]] || exit 1
version=$1 revision=$2 tag=$3 commit=$4 sha=$5 fingerprint=$6
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ && "$revision" =~ ^[1-9][0-9]{0,9}$ &&
   "$tag" == "native/v$version" && "$commit" =~ ^[a-f0-9]{40}$ && "$sha" =~ ^[a-f0-9]{64}$ && "$fingerprint" =~ ^[0-9A-F]{40}$ ]] || exit 1
work=$(mktemp -d "${RUNNER_TEMP:?}/copr-released-source.XXXXXXXX")
chmod 700 "$work"
trap 'rm -rf -- "$work"' EXIT
git fetch --no-tags origin "refs/tags/$tag:refs/acceptance/native-tag"
[[ "$(git cat-file -t refs/acceptance/native-tag)" == tag ]]
[[ "$(git rev-parse refs/acceptance/native-tag^{commit})" == "$commit" ]]
git archive --format=tar "$commit" LICENSE README.md core_lib native_desktop scripts/native_deb.py scripts/native_rpm.py scripts/native_rpm_licenses.py scripts/fedora_rpm_candidate.sh docs/prototypes/preview-bus.conf > "$work/source.tar"
bash scripts/copr_native_acceptance.sh "$version" "$revision" "$sha" "$fingerprint" "$work/source.tar"
rm -rf -- "$work"
[[ ! -e "$work" && ! -L "$work" ]]
trap - EXIT
