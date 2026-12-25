#!/usr/bin/env bash
# Execute inside a disposable Fedora 45 x86_64 container only.
set -Eeuo pipefail
source /etc/os-release
[[ "$ID" == fedora && "$VERSION_ID" == 45 && "$(uname -m)" == x86_64 ]]
[[ -f /.dockerenv && ${RQS_FEDORA_CANDIDATE:-} == 1 ]] || { echo "Refusing non-candidate container" >&2; exit 1; }
[[ $# == 3 && -f "$2" && -d "$3" && ! -L "$3" ]]
mode=$1
archive=$(realpath "$2")
output=$(realpath "$3")
[[ "$archive" == /input/source.tar && "$output" == /output ]]
work=$(mktemp -d)
chmod 700 "$work"
trap 'rm -rf -- "$work"' EXIT
# Input is the exact Git-generated source snapshot, never an arbitrary user tar.
mkdir "$work/src"
tar --extract --file "$archive" --directory "$work/src" --no-same-owner --no-same-permissions
cd "$work/src"
[[ -f scripts/native_rpm.py && -f native_desktop/Cargo.lock && -f core_lib/Cargo.lock ]]
export PYTHONDONTWRITEBYTECODE=1
version_revision=$(python3 scripts/native_rpm.py generation)
version=${version_revision%-*}
revision=${version_revision##*-}
package="rquickshare-native-$version-$revision.fc45.x86_64.rpm"
srpm="rquickshare-native-$version-$revision.fc45.src.rpm"
if [[ "$mode" == build ]]; then
  [[ ! -e "$output/$package" && ! -e "$output/$srpm" ]]
  # Pin the complete source dependency graph with both existing lockfiles, then
  # build from the corresponding source RPM without network-dependent Cargo resolution.
  mkdir .cargo
  cargo vendor --locked --versioned-dirs --manifest-path native_desktop/Cargo.toml --sync core_lib/Cargo.toml vendor > .cargo/config.toml
  python3 scripts/native_rpm_licenses.py verify
  mkdir -p "$work/rpm"/{SOURCES,SPECS,BUILD,BUILDROOT,RPMS,SRPMS}
  python3 scripts/native_rpm.py render-spec > "$work/rpm/SPECS/rquickshare-native.spec"
  cd "$work"
  mv src "rquickshare-native-$version"
  tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@${SOURCE_DATE_EPOCH:?}" -cf - "rquickshare-native-$version" | gzip -n > "$work/rpm/SOURCES/rquickshare-native-$version.tar.gz"
  rpmbuild -ba --define "_topdir $work/rpm" "$work/rpm/SPECS/rquickshare-native.spec"
  [[ -f "$work/rpm/RPMS/x86_64/$package" && -f "$work/rpm/SRPMS/$srpm" ]]
  actual_srpm="$work/rpm/SRPMS/$srpm"
  python3 "$work/rquickshare-native-$version/scripts/native_rpm.py" verify-srpm "$actual_srpm" "$work/rpm/SPECS/rquickshare-native.spec" "$work/rpm/SOURCES/rquickshare-native-$version.tar.gz"
  install -m 0644 "$work/rpm/RPMS/x86_64/$package" "$output/$package"
  install -m 0644 "$work/rpm/SRPMS/$srpm" "$output/$srpm"
  (cd "$output"; sha256sum "$package" > "$package.sha256"; sha256sum "$srpm" > "$srpm.sha256")
elif [[ "$mode" == verify ]]; then
  [[ $(id -u) == 0 ]]
  (cd "$output"; sha256sum -c "$package.sha256" "$srpm.sha256")
  [[ $(rpm -qp --qf '%{NAME}|%{VERSION}|%{RELEASE}|%{ARCH}' "$output/$package") == "rquickshare-native|$version|$revision.fc45|x86_64" ]]
  expected_license=$(python3 -c 'import json; print(" AND ".join(json.load(open("native_desktop/packaging/licenses/fedora-policy.json"))["binary_licenses"]))')
  [[ $(rpm -qp --qf '%{LICENSE}' "$output/$package") == "$expected_license" ]]
  [[ $(rpm -qp --qf '%{SOURCEPACKAGE}|%{NAME}|%{VERSION}|%{RELEASE}' "$output/$srpm") == "1|rquickshare-native|$version|$revision.fc45" ]]
  # This is an unsigned local candidate in an isolated disposable root only.
  # Normal distribution dependency and repository signature enforcement is retained.
  ! rpm -q rquickshare-native >/dev/null 2>&1
  # The minimal Fedora image sets tsflags=nodocs. Exercise the full payload,
  # including RPM %doc files, without changing global DNF policy.
  dnf -y --setopt=tsflags= --setopt=localpkg_gpgcheck=0 --setopt=install_weak_deps=False install "$output/$package"
  python3 scripts/native_rpm.py verify-installed
  mkdir -m 700 "$work/home"
  export HOME="$work/home" XDG_CONFIG_HOME="$work/home/config" XDG_DATA_HOME="$work/home/data"
  printf 'synthetic owner data\n' > "$HOME/sentinel"
  sentinel=$(sha256sum "$HOME/sentinel")
  unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
  for binary in /usr/bin/rquickshare /usr/libexec/rquickshare-daemon /usr/libexec/rquickshare-preview-helper; do
    libraries=$(ldd -r "$binary")
    ! grep -Eiq 'not found|undefined symbol' <<< "$libraries"
  done
  /usr/bin/rquickshare --help | grep -F 'native tray client'
  /usr/libexec/rquickshare-daemon --check | grep -F 'no service started'
  /usr/libexec/rquickshare-preview-helper --help | grep -F 'Requires Bubblewrap sandbox'
  test ! -e /etc/systemd/user/graphical-session.target.wants/rquickshare-desktop.service
  dnf -y --setopt=tsflags= --setopt=localpkg_gpgcheck=0 reinstall "$output/$package"
  python3 scripts/native_rpm.py verify-installed
  dnf -y --setopt=clean_requirements_on_remove=False remove rquickshare-native
  ! rpm -q rquickshare-native >/dev/null 2>&1
  python3 - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,'scripts')
import native_rpm
assert not any((Path('/') / name).exists() for name in native_rpm.FILES)
assert not Path('/var/lib/rquickshare-native/ready-v1.sha256').exists()
PY
  test "$(sha256sum "$HOME/sentinel")" = "$sentinel"
  echo 'PASS Fedora RPM clean install, offline loader, reinstall, receipt and removal; no graphical or peer acceptance'
else
  exit 2
fi
