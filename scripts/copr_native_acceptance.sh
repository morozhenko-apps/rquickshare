#!/usr/bin/env bash
# Read-only native COPR repository acceptance, in a disposable Fedora 45 container.
set -Eeuo pipefail
refuse() { printf 'COPR acceptance refused: %s\n' "$1" >&2; exit 1; }
valid_identity() {
  [[ "$1" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ && ${#1} -le 32 &&
     "$2" =~ ^[1-9][0-9]{0,9}$ && "$3" =~ ^[0-9a-f]{64}$ && "$4" =~ ^[0-9A-F]{40}$ ]]
}
fetch_exact() {
  local url=$1 output=$2 maximum=$3 status
  [[ ! -e "$output" && ! -L "$output" ]] || refuse 'download target already exists'
  status=$(curl -fsS --proto '=https' --max-time 120 --max-filesize "$maximum" \
    --output "$output" --write-out '%{http_code}' "$url") || refuse 'public download failed'
  [[ "$status" == 200 && -s "$output" ]] || refuse 'public download was not HTTP 200'
}
check_cached_rpm() {
  local cache=$1 name=$2 sha=$3
  local -a rpms
  mapfile -d '' -t rpms < <(find "$cache" -type f -name "$name.rpm" -print0)
  [[ ${#rpms[@]} == 1 ]] || refuse 'exact repository RPM not retained by DNF'
  printf '%s  %s\n' "$sha" "${rpms[0]}" | sha256sum --check --status ||
    refuse 'installed repository RPM differs from verified public bytes'
}
inside() {
  [[ $# == 4 && -f /.dockerenv && $(id -u) == 0 && -f /input/source.tar && -f /copr_repository_download.py ]] || refuse 'container only'
  local version=$1 revision=$2 sha=$3 fpr=$4
  valid_identity "$version" "$revision" "$sha" "$fpr" || refuse 'bad identity'
  source /etc/os-release
  [[ "$ID" == fedora && "$VERSION_ID" == 45 && "$(uname -m)" == x86_64 ]] || refuse 'unexpected Fedora ABI'
  dnf -y --setopt=install_weak_deps=False install curl gnupg2 python3 tar gzip findutils diffutils
  local base='https://download.copr.fedorainfracloud.org/results/morozhenko/rquickshare'
  local release="$revision.fc45" repo='rquickshare-copr-verified'
  local name="rquickshare-native-$version-$release.x86_64"
  local source_name="rquickshare-native-$version-$release.src.rpm"
  local url="$base/fedora-45-x86_64/Packages/r/$name.rpm"
  local work cleanup_command repo_file="/etc/yum.repos.d/$repo.repo"
  [[ ! -e "$repo_file" && ! -L "$repo_file" ]] || refuse 'repository config already exists'
  work=$(mktemp -d /tmp/copr-acceptance.XXXXXX)
  chmod 700 "$work"
  printf -v cleanup_command 'rm -rf -- %q; rm -f -- %q' "$work" "$repo_file"
  trap "$cleanup_command" EXIT
  mkdir -m 700 "$work/gnupg" "$work/rpmdb" "$work/src" "$work/cache"
  tar --extract --file /input/source.tar --directory "$work/src" --no-same-owner --no-same-permissions
  cd "$work/src"
  export PYTHONDONTWRITEBYTECODE=1
  [[ "$(python3 scripts/native_rpm.py generation)" == "$version-$revision" ]] || refuse 'released source generation differs'
  fetch_exact "$base/pubkey.gpg" "$work/pubkey.gpg" 1048576
  local actual
  actual=$(GNUPGHOME="$work/gnupg" gpg --batch --show-keys --with-colons "$work/pubkey.gpg" | awk -F: '$1=="fpr"{print $10}')
  [[ "$actual" == "$fpr" ]] || refuse 'unexpected signing key fingerprint'
  rpmkeys --import "$work/pubkey.gpg"
  python3 /copr_repository_download.py "$version" "$revision" "$sha" "$work/package.rpm" || refuse 'repository package download failed'
  printf '%s  %s\n' "$sha" "$work/package.rpm" | sha256sum --check --status || refuse 'published package digest mismatch'
  local expected="rquickshare-native|0|$version|$release|x86_64|$source_name"
  local fmt='%{NAME}|%{EPOCHNUM}|%{VERSION}|%{RELEASE}|%{ARCH}|%{SOURCERPM}'
  [[ $(rpm -qp --qf "$fmt" "$work/package.rpm") == "$expected" ]] || refuse 'unexpected RPM NEVRA or source'
  rpmkeys --dbpath "$work/rpmdb" --import "$work/pubkey.gpg"
  local signature
  signature=$(rpmkeys --dbpath "$work/rpmdb" --checksig --verbose "$work/package.rpm")
  grep -Ei 'signature.*OK' <<< "$signature" || refuse 'COPR package signature not verified'
  cat > "$repo_file" <<REPO
[$repo]
name=rQuickShare verified COPR
baseurl=$base/fedora-45-x86_64/
enabled=1
gpgcheck=1
gpgkey=file://$work/pubkey.gpg
skip_if_unavailable=False
REPO
  local location
  location=$(dnf -q repoquery --repo="$repo" --location "$name")
  [[ "$location" == "$url" ]] || refuse 'unexpected repository package location'
  ! rpm -q rquickshare-native >/dev/null 2>&1 || refuse 'package preinstalled'
  # Repository installation must consume the very bytes whose independent
  # checksum and signature were established above. A missing cache is failure.
  local -a flags=(--setopt=tsflags= --setopt=install_weak_deps=False --setopt=keepcache=True --setopt="system_cachedir=$work/cache")
  dnf -y "${flags[@]}" install --from-repo="$repo" "$name"
  check_cached_rpm "$work/cache" "$name" "$sha"
  [[ $(rpm -q --qf "$fmt" rquickshare-native) == "$expected" ]] || refuse 'unexpected installed RPM'
  python3 scripts/native_rpm.py verify-installed
  mkdir -m 700 "$work/home"
  export HOME="$work/home" XDG_CONFIG_HOME="$work/home/config" XDG_DATA_HOME="$work/home/data"
  printf 'synthetic owner data\n' > "$HOME/sentinel"
  local sentinel binary libraries
  sentinel=$(sha256sum "$HOME/sentinel")
  unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
  for binary in /usr/bin/rquickshare /usr/libexec/rquickshare-daemon /usr/libexec/rquickshare-preview-helper; do
    libraries=$(ldd -r "$binary")
    ! grep -Eiq 'not found|undefined symbol' <<< "$libraries" || refuse 'runtime libraries missing'
  done
  /usr/bin/rquickshare --help | grep -F 'native tray client'
  /usr/libexec/rquickshare-daemon --check | grep -F 'no service started'
  /usr/libexec/rquickshare-preview-helper --help | grep -F 'Requires Bubblewrap sandbox'
  test ! -e /etc/systemd/user/graphical-session.target.wants/rquickshare-desktop.service
  dnf -y "${flags[@]}" reinstall --from-repo="$repo" "$name"
  check_cached_rpm "$work/cache" "$name" "$sha"
  python3 scripts/native_rpm.py verify-installed
  dnf -y --setopt=clean_requirements_on_remove=False remove rquickshare-native
  ! rpm -q rquickshare-native >/dev/null 2>&1 || refuse 'removal failed'
  python3 - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, 'scripts')
import native_rpm
assert not any((Path('/') / name).exists() for name in native_rpm.FILES)
assert not Path('/var/lib/rquickshare-native/ready-v1.sha256').exists()
PY
  [[ "$(sha256sum "$HOME/sentinel")" == "$sentinel" ]] || refuse 'synthetic owner data changed'
  cd /
  rm -rf -- "$work"
  rm -f -- "$repo_file"
  [[ ! -e "$work" && ! -L "$work" && ! -e "$repo_file" && ! -L "$repo_file" ]] || refuse 'temporary files remain'
  trap - EXIT
  printf 'PASS signed COPR RPM, exact DNF repository install, readiness, loader, reinstall and removal; no GUI or peer acceptance\n'
}
if [[ ${1:-} == --inside ]]; then shift; inside "$@"; exit; fi
[[ $# == 5 && ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || refuse 'GitHub-hosted verification only'
[[ ${GITHUB_WORKFLOW_REF:-} == morozhenko-apps/rquickshare/.github/workflows/copr-release.yml@refs/heads/master ||
   ${GITHUB_WORKFLOW_REF:-} == morozhenko-apps/rquickshare/.github/workflows/copr-release.yml@refs/heads/dev ]] || refuse 'unexpected workflow'
valid_identity "$1" "$2" "$3" "$4" || refuse 'bad identity'
[[ ${GITHUB_RUN_ID:-} =~ ^[0-9]+$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[0-9]+$ ]] || refuse 'missing run identity'
[[ -f "$5" && ! -L "$5" ]] || refuse 'missing exact released source archive'
owner="$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"; name="copr-acceptance-$owner"
script=$(realpath "$0")
helper="$(dirname "$script")/copr_repository_download.py"
[[ -f "$helper" && ! -L "$helper" ]] || refuse 'missing repository download verifier'
archive=$(realpath "$5")
[[ "$archive" == "$RUNNER_TEMP"/copr-released-source.*/source.tar ]] || refuse 'unexpected source archive'
fedora_helper="$(dirname "$script")/fedora_release_image.sh"
FEDORA=$(bash "$fedora_helper" prepare copr)
trap 'bash "$fedora_helper" cleanup copr' EXIT
if ! timeout --signal=TERM --kill-after=30s 25m docker run --rm --platform linux/amd64 --pull=never --name "$name" \
    --security-opt=no-new-privileges --label "org.copr-acceptance.owner=$owner" \
    --mount "type=bind,source=$script,target=/acceptance.sh,readonly" \
    --mount "type=bind,source=$helper,target=/copr_repository_download.py,readonly" \
    --mount "type=bind,source=$archive,target=/input/source.tar,readonly" \
    --entrypoint /bin/bash "$FEDORA" /acceptance.sh --inside "$1" "$2" "$3" "$4"; then
  if docker container inspect "$name" >/dev/null 2>&1; then
    [[ $(docker container inspect --format '{{ index .Config.Labels "org.copr-acceptance.owner" }}' "$name") == "$owner" ]] || refuse 'unexpected container ownership'
    docker container rm -f "$name" >/dev/null
  fi
  refuse 'native transaction failed'
fi
bash "$fedora_helper" cleanup copr
trap - EXIT
