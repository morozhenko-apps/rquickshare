#!/bin/bash
# Exact package migration in a fresh GitHub-hosted login and virtual display.
set -Eeuo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && ${GITHUB_REF:-} == refs/heads/dev ]]
source /etc/os-release
[[ $VERSION_ID == 26.04 && $(cat /proc/1/comm) == systemd ]]
systemctl is-active --quiet systemd-logind
[[ $# == 2 && $(id -u) != 0 ]]
baseline=$(realpath -e "$1")
candidate=$(realpath -e "$2")
for spec in "$baseline:1.0.2-1" "$candidate:1.0.3-1"; do
  package=${spec%:*}; version=${spec##*:}
  [[ $(dpkg-deb -f "$package" Package) == rquickshare-native && $(dpkg-deb -f "$package" Version) == "$version" && $(dpkg-deb -f "$package" Architecture) == amd64 ]]
done
# Never replace an unrelated existing installation, even on a hosted VM.
if dpkg-query -W rquickshare-native >/dev/null 2>&1 || dpkg-query -W rquickshare >/dev/null 2>&1; then
  echo "Existing installation; refusing test" >&2; exit 1
fi
scratch=$(mktemp -d /tmp/rqs-installed.XXXXXXXX)
account="rqs-ci-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
home="$scratch/home"
created_uid= session_pid= install_started= phase=setup
cleanup() {
  status=$?
  trap - EXIT
  if [[ $status != 0 ]]; then echo "FAIL: installed migration phase $phase" >&2; fi
  if [[ -n $created_uid ]]; then
    if [[ $(id -u "$account" 2>/dev/null) != "$created_uid" ]]; then
      echo 'Synthetic account identity changed; refusing cleanup' >&2; exit 1
    fi
    sudo -n loginctl terminate-user "$account" >/dev/null 2>&1 || true
    if [[ -n $session_pid ]]; then wait "$session_pid" || true; fi
    sudo -n userdel "$account" || status=1
    ! getent passwd "$account" >/dev/null || status=1
  fi
  if [[ -n $install_started ]]; then
    sudo -n dpkg --purge rquickshare-native || status=1
    ! dpkg-query -W rquickshare-native >/dev/null 2>&1 || status=1
    test ! -e /var/lib/rquickshare-native/ready-v1.sha256 || status=1
  fi
  if [[ -d $scratch && ! -L $scratch && $(realpath -e "$scratch") == "$scratch" && -O $scratch ]]; then
    sudo -n rm -r -- "$scratch" || status=1
    test ! -e "$scratch" || status=1
  else status=1; fi
  exit "$status"
}
trap cleanup EXIT
phase=baseline-install
install_started=1
sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$baseline"
[[ $(dpkg-query -W -f='${db:Status-Status} ${Version}' rquickshare-native) == 'installed 1.0.2-1' ]]
phase=login
if getent passwd "$account" >/dev/null; then exit 1; fi
chmod 0711 "$scratch"
sudo -n useradd --create-home --home-dir "$home" --shell /bin/bash "$account"
created_uid=$(id -u "$account")
[[ $created_uid -ge 1000 ]]
sudo -n -u "$account" mkfifo -m 600 "$home/ready" "$home/release"
cat > "$scratch/session.sh" <<'SESSION'
#!/bin/bash
set -Eeuo pipefail
uid=$(id -u)
[[ -n ${XDG_SESSION_ID:-} && ${XDG_RUNTIME_DIR:-} == "/run/user/$uid" ]]
[[ $(loginctl show-session "$XDG_SESSION_ID" -p User --value) == "$uid" ]]
[[ $(loginctl show-user "$uid" -p Linger --value) == no && -n $(loginctl show-user "$uid" -p Sessions --value) ]]
test -S "$XDG_RUNTIME_DIR/bus"
busctl --user get-property org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus Features | grep -q '"SystemdActivation"'
export GTK_A11Y=none GDK_BACKEND=x11 GSK_RENDERER=cairo
systemctl --user import-environment DISPLAY XAUTHORITY GTK_A11Y GDK_BACKEND GSK_RENDERER
activate() {
  timeout 30s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus StartServiceByName su io.github.morozhenko_apps.RQuickShare.Desktop 0 | grep -Eq '^u [12]$'
  timeout 30s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus StartServiceByName su io.github.morozhenko_apps.RQuickShare 0 | grep -Eq '^u [12]$'
}
activate
printf 'baseline\n' > "$HOME/ready"
IFS= read -r command < "$HOME/release"
[[ $command == cold ]]
# Stop only the two installed workers in this fresh login. The broker must
# again activate them; never start the units directly to make the gate pass.
timeout 30s systemctl --user stop rquickshare-desktop.service rquickshare-daemon.service
for unit in desktop daemon; do
  [[ $(systemctl --user show "rquickshare-$unit.service" -p ActiveState --value) == inactive ]]
done
for name in io.github.morozhenko_apps.RQuickShare io.github.morozhenko_apps.RQuickShare.Desktop; do
  [[ $(busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s "$name") == 'b false' ]]
done
activate
printf 'cold\n' > "$HOME/ready"
IFS= read -r command < "$HOME/release"
[[ $command == done ]]
timeout 30s systemctl --user stop rquickshare-desktop.service rquickshare-daemon.service
printf 'passed\n' > "$HOME/receipt"
SESSION
chmod 0755 "$scratch/session.sh"
printf -v command 'sudo -n timeout 480s machinectl shell %q /usr/bin/xvfb-run -a /bin/bash %q' "$account@.host" "$scratch/session.sh"
script -q -e -c "$command" /dev/null </dev/null &
session_pid=$!
read_phase() { sudo -n timeout 90s bash -c 'IFS= read -r received < "$1"; [[ $received == "$2" ]]' _ "$home/ready" "$1"; }
release_phase() { sudo -n timeout 10s bash -c 'printf "%s\n" "$2" > "$1"' _ "$home/release" "$1"; }
manager() { sudo -n systemctl --no-ask-password --user --machine="$account@.host" "$@"; }
broker() { sudo -n -u "$account" env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$created_uid/bus" busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus "$@"; }
workers() {
  local role unit executable bus pid owner installed observed
  for role in desktop daemon; do
    unit=rquickshare-$role.service
    if [[ $role == desktop ]]; then executable=/usr/bin/rquickshare; bus=io.github.morozhenko_apps.RQuickShare.Desktop
    else executable=/usr/libexec/rquickshare-daemon; bus=io.github.morozhenko_apps.RQuickShare; fi
    [[ $(manager show "$unit" -p ActiveState --value) == active ]] || return 1
    [[ $(manager show "$unit" -p FragmentPath --value) == "/usr/lib/systemd/user/$unit" ]] || return 1
    [[ -z $(manager show "$unit" -p DropInPaths --value) ]] || return 1
    pid=$(manager show "$unit" -p MainPID --value) || return 1
    [[ $pid =~ ^[1-9][0-9]*$ ]] || return 1
    owner=$(sudo -n stat -c '%u' "/proc/$pid") || return 1
    [[ $owner == "$created_uid" ]] || return 1
    [[ $(sudo -n stat -Lc '%u' "/proc/$pid/exe") == 0 ]] || return 1
    installed=$(stat -Lc '%d:%i' "$executable") || return 1
    observed=$(sudo -n stat -Lc '%d:%i' "/proc/$pid/exe") || return 1
    [[ $installed == "$observed" ]] || return 1
    [[ $(broker GetConnectionUnixProcessID s "$bus") == "u $pid" ]] || return 1
    printf '%s\n' "$pid"
  done
}
read_phase baseline
baseline_pids=$(workers)
[[ $(wc -l <<< "$baseline_pids") == 2 ]]
login_preference=$(manager show rquickshare-desktop.service -p UnitFileState --value)
[[ -n $login_preference ]]
echo 'PASS: baseline package owns both running services and D-Bus names'
phase=migration
sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$candidate"
[[ $(dpkg-query -W -f='${db:Status-Status} ${Version}' rquickshare-native) == 'installed 1.0.3-1' ]]
sudo -n cmp /usr/share/rquickshare-native/ready-v1.sha256 /var/lib/rquickshare-native/ready-v1.sha256
[[ $(stat -c '%u:%a' /var/lib/rquickshare-native/ready-v1.sha256) == 0:644 ]]
# Do not request activation after upgrading: replacement must be session/package
# owned. Allow only a bounded condition-based wait for the real D-Bus owners.
deadline=$((SECONDS + 30))
while ! migrated_pids=$(workers 2>/dev/null); do
  [[ $SECONDS -lt $deadline ]] || { echo 'Replacement of both D-Bus owners was not confirmed' >&2; exit 1; }
  sleep 1
done
[[ $(wc -l <<< "$migrated_pids") == 2 && $baseline_pids != "$migrated_pids" ]]
while IFS= read -r pid; do ! grep -Fxq "$pid" <<< "$migrated_pids" || exit 1; done <<< "$baseline_pids"
[[ $(manager show rquickshare-desktop.service -p UnitFileState --value) == "$login_preference" ]]
echo 'PASS: exact 1.0.3 migration replaced both workers without enabling login startup'
phase=cold-activation
release_phase cold
read_phase cold
cold_pids=$(workers)
[[ $(wc -l <<< "$cold_pids") == 2 ]]
while IFS= read -r pid; do ! grep -Fxq "$pid" <<< "$cold_pids" || exit 1; done <<< "$migrated_pids"
release_phase done
wait "$session_pid"
session_pid=
[[ $(sudo -n cat "$home/receipt") == passed ]]
echo 'PASS: cold D-Bus activation of both installed candidate workers (virtual display)'
phase=cleanup
