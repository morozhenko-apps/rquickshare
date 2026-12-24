#!/bin/bash
# Exact package migration in a fresh GitHub-hosted login and virtual KDE Wayland output.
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
wait_owned_user_exit() {
  local deadline=$((SECONDS + 30)) remaining
  while :; do
    remaining=$(ps -eo uid=,ruid= | awk -v uid="$created_uid" '$1 == uid || $2 == uid { n++ } END { print n+0 }') || return 1
    [[ $remaining =~ ^[0-9]+$ ]] || return 1
    [[ $remaining == 0 ]] && return 0
    [[ $SECONDS -lt $deadline ]] || return 1
    sleep 1
  done
}
classify_startup_journal() {
  local role=$1 journal=$2 line label found=0
  local -A emitted=()
  [[ $role == daemon || $role == desktop ]] || return 1
  if [[ -z $journal || $journal == '-- No entries --' ]]; then
    printf 'journal-%s=empty\n' "$role"
    return 0
  fi
  while IFS= read -r line; do
    label=
    case "$role:$line" in
      'daemon:Native startup error: Arguments') label=arguments ;;
      'daemon:Native startup error: Paths') label=paths ;;
      'daemon:Native startup error: Address') label=address ;;
      'daemon:Native startup error: Owner') label=owner ;;
      'daemon:Native startup error: Socket') label=socket ;;
      'daemon:Native startup error: Random') label=random ;;
      'daemon:Native startup error: Signal') label=signal ;;
      'daemon:Native startup error: Settings('*')') label=settings ;;
      'daemon:Native startup error: NativeSettings('*')') label=native-settings ;;
      'daemon:Native startup error: Bus(Transport)') label=bus-transport ;;
      'daemon:Native startup error: Bus(Runtime('*'))') label=bus-runtime ;;
      'daemon:Native startup error: Bus(Coordinator('*'))') label=bus-coordinator ;;
      'desktop:rQuickShare Native: Invalid session runtime directory') label=invalid-runtime-directory ;;
      'desktop:rQuickShare Native: Missing session runtime directory') label=missing-runtime-directory ;;
      'desktop:rQuickShare Native: Invalid session bus address') label=invalid-bus-address ;;
      'desktop:rQuickShare Native: Another native panel owns this session or runtime access is unavailable') label=owner ;;
      'desktop:rQuickShare Native: Cannot create native runtime') label=runtime ;;
      'desktop:rQuickShare Native: Cannot observe process shutdown') label=shutdown-observer ;;
      'desktop:rQuickShare Native: GTK display is unavailable') label=display-unavailable ;;
      'desktop:rQuickShare Native: GTK display is unavailable. Start rQuickShare in an active Wayland session with Layer Shell.') label=display-unavailable ;;
      'desktop:rQuickShare Native: A native Wayland display is required.'*) label=wayland-required ;;
      'desktop:rQuickShare Native: This Wayland compositor does not support Layer Shell (zwlr_layer_shell_v1).'*) label=unsupported-layer-shell ;;
      'desktop:rQuickShare Native: This desktop does not support GTK4 Layer Shell.'*) label=unsupported-layer-shell ;;
      'desktop:rQuickShare Native: KDE tray watcher unavailable or changed') label=tray-unavailable ;;
      'desktop:rQuickShare Native: Cannot observe desktop privacy state') label=privacy-state-unavailable ;;
      'desktop:rQuickShare Native: Another panel owns the desktop service or registration failed') label=registration ;;
      'desktop:rQuickShare Native: GTK application failed') label=gtk-application ;;
      'desktop:rQuickShare Native: Desktop service connection lost. Restart the panel.') label=desktop-connection-lost ;;
      'desktop:rQuickShare Native: Tray watcher changed. Restart the panel.') label=tray-changed ;;
      'desktop:rQuickShare Native: Cannot start the updated native desktop') label=desktop-exec-failed ;;
      'desktop:Cannot start the updated native desktop: '*) label=desktop-exec-failed ;;
      'daemon:Cannot start the updated native daemon: '*) label=daemon-exec-failed ;;
    esac
    if [[ -n $label && ! ${emitted[$label]+present} ]]; then
      printf 'journal-%s=%s\n' "$role" "$label"
      emitted[$label]=1
      found=1
    fi
  done <<< "$journal"
  if [[ $found == 0 ]]; then
    printf 'journal-%s=unclassified\n' "$role"
  fi
}
cleanup() {
  status=$?
  trap - EXIT
  if [[ $status != 0 ]]; then
    echo "FAIL: installed migration phase $phase" >&2
    if [[ -n $created_uid && $(id -u "$account" 2>/dev/null) == "$created_uid" ]] &&
       sudo -n -u "$account" test -f "$home/session-diagnostic" &&
       ! sudo -n -u "$account" test -L "$home/session-diagnostic"; then
      # Print only fixed phase names and allowlisted unit/result fields.
      sudo -n -u "$account" grep -E '^(session-phase=(login|wayland|watcher-(activation|control|load|owner|protocol)|baseline-activation|cold-activation|shutdown)|rquickshare-(desktop|daemon)\.service|ActiveState=[a-z-]+|SubState=[a-z-]+|Result=[a-z-]+|ExecMainStatus=[0-9]+|manager-(runtime|session-bus|wayland)=(match|missing|other|unavailable)|runtime-owner-mode=(valid|invalid|unavailable))$' "$home/session-diagnostic" | head -24 || true
    fi
    if [[ -n $created_uid && $(id -u "$account" 2>/dev/null) == "$created_uid" ]]; then
      # The synthetic login may not be able to read its own systemd journal.
      # Root is already required for this disposable VM; read only its UID,
      # exact package-owned unit and current boot, never print the raw reply.
      sudo -n timeout 5s journalctl --sync >/dev/null 2>&1 || true
      for role in daemon desktop; do
        if journal=$(sudo -n timeout 10s journalctl -b --quiet --no-pager -o cat -n 40 \
            "_UID=$created_uid" "_SYSTEMD_USER_UNIT=rquickshare-$role.service" 2>/dev/null); then
          classify_startup_journal "$role" "$journal"
        else
          printf 'journal-%s=unavailable\n' "$role"
        fi
      done
    fi
  fi
  if [[ -n $created_uid ]]; then
    if [[ $(id -u "$account" 2>/dev/null) != "$created_uid" ]]; then
      echo 'Synthetic account identity changed; refusing cleanup' >&2; exit 1
    fi
    sudo -n loginctl terminate-user "$account" >/dev/null 2>&1 || true
    if [[ -n $session_pid ]]; then wait "$session_pid" || true; fi
    if ! wait_owned_user_exit; then
      echo 'Synthetic account still owns processes; refusing deletion' >&2
      exit 1
    fi
    sudo -n userdel "$account" || exit 1
    ! getent passwd "$account" >/dev/null || exit 1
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
phase=idle-fixture
# A private later revision with identical program payloads; the canonical later
# control scripts must not contain the one-time migration exception.
PYTHONPATH="$(dirname "$0")" python3 -c 'from pathlib import Path; import sys; from native_installed_candidate import derive_idle_revision; derive_idle_revision(Path(sys.argv[1]), Path(sys.argv[2]))' "$candidate" "$scratch/idle-fixture"
idle_fixture="$scratch/idle-fixture/rquickshare-native_1.0.3-2_amd64.deb"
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
session_phase=login
kwin_pid=
kded_pid=
report_env() {
  local label=$1 key=$2 expected=$3 value
  if [[ -z $expected ]]; then
    printf 'manager-%s=unavailable\n' "$label"
    return 0
  fi
  if ! grep -q "^$key=" <<< "$manager_env"; then
    printf 'manager-%s=missing\n' "$label"
    return 0
  fi
  value=$(sed -n "s/^$key=//p" <<< "$manager_env")
  if [[ $value == "$expected" ]] ||
     [[ $label == session-bus && $value == "$expected",guid=* && ${value#"$expected",guid=} =~ ^[0-9a-fA-F]{32}$ ]]; then
    printf 'manager-%s=match\n' "$label"
  else
    printf 'manager-%s=other\n' "$label"
  fi
}
finish_session() {
  status=$?
  trap - EXIT
  if [[ $status != 0 ]]; then
    {
      printf 'session-phase=%s\n' "$session_phase"
      for unit in rquickshare-desktop.service rquickshare-daemon.service; do
        printf '%s\n' "$unit"
        systemctl --user show "$unit" -p ActiveState -p SubState -p Result -p ExecMainStatus 2>/dev/null || true
      done
      # Only fixed predicates, not environment values or paths.
      if [[ -n ${XDG_RUNTIME_DIR:-} ]] && mode_owner=$(stat -c '%a:%u' "$XDG_RUNTIME_DIR" 2>/dev/null); then
        if [[ $mode_owner == "700:$uid" ]]; then echo 'runtime-owner-mode=valid'
        else echo 'runtime-owner-mode=invalid'; fi
      else echo 'runtime-owner-mode=unavailable'; fi
      if manager_env=$(systemctl --user show-environment 2>/dev/null); then
        report_env runtime XDG_RUNTIME_DIR "${XDG_RUNTIME_DIR:-}"
        expected_bus=
        if [[ -n ${XDG_RUNTIME_DIR:-} ]]; then expected_bus="unix:path=$XDG_RUNTIME_DIR/bus"; fi
        report_env session-bus DBUS_SESSION_BUS_ADDRESS "$expected_bus"
        report_env wayland WAYLAND_DISPLAY "${WAYLAND_DISPLAY:-}"
      else
        for label in runtime session-bus wayland; do printf 'manager-%s=unavailable\n' "$label"; done
      fi
    } > "$HOME/session-diagnostic"
    timeout 5s bash -c 'printf "failed\n" > "$1"' _ "$HOME/ready" || true
  fi
  # KDED and KWin are owned graphical-session prerequisites. Stop them in
  # dependency order, then let root terminate only this disposable account.
  if [[ -n $kded_pid ]] && jobs -pr | grep -Fxq "$kded_pid"; then
    kill -TERM "$kded_pid" || true
    wait "$kded_pid" || true
  fi
  if [[ -n $kwin_pid ]] && jobs -pr | grep -Fxq "$kwin_pid"; then
    kill -TERM "$kwin_pid" || true
    wait "$kwin_pid" || true
  fi
  exit "$status"
}
trap finish_session EXIT
verify_activation_manager_environment() {
  local manager_env=$1
  grep -Fxq "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" <<< "$manager_env" &&
    grep -Fxq "DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS" <<< "$manager_env"
}
prepare_activation_environment() {
  local uid=$1 manager_env runtime_owner bus_owner manager_pid deadline
  [[ ${XDG_RUNTIME_DIR:-} == "/run/user/$uid" && -d $XDG_RUNTIME_DIR && ! -L $XDG_RUNTIME_DIR ]] || { echo 'activation-environment=invalid-runtime'; return 1; }
  runtime_owner=$(stat -c '%u:%a' "$XDG_RUNTIME_DIR") || return 1
  [[ $runtime_owner == "$uid:700" ]] || { echo 'activation-environment=runtime-owner-invalid'; return 1; }
  [[ -S "$XDG_RUNTIME_DIR/bus" && ! -L "$XDG_RUNTIME_DIR/bus" ]] || return 1
  bus_owner=$(stat -c '%u' "$XDG_RUNTIME_DIR/bus") || return 1
  [[ $bus_owner == "$uid" ]] || { echo 'activation-environment=bus-owner-invalid'; return 1; }
  # The PAM login is the authority for these two values. Never import an
  # inherited runner address or write to another user's session manager.
  export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
  [[ $(timeout 10s loginctl show-user "$uid" -p Service --value) == "user@$uid.service" ]] || { echo 'activation-environment=manager-service-invalid'; return 1; }
  deadline=$((SECONDS + 15))
  while ! [[ -S "$XDG_RUNTIME_DIR/systemd/private" ]]; do
    [[ $SECONDS -lt $deadline ]] || { echo 'activation-environment=manager-socket-unavailable'; return 1; }
    sleep 1
  done
  [[ ! -L "$XDG_RUNTIME_DIR/systemd/private" && $(stat -c '%u' "$XDG_RUNTIME_DIR/systemd/private") == "$uid" ]] || { echo 'activation-environment=manager-socket-owner-invalid'; return 1; }
  manager_pid=$(timeout 10s systemctl show "user@$uid.service" -p MainPID --value) || return 1
  [[ $manager_pid =~ ^[1-9][0-9]*$ && $(stat -c '%u' "/proc/$manager_pid") == "$uid" ]] || { echo 'activation-environment=manager-process-owner-invalid'; return 1; }
  # Update the broker and the verified systemd user manager independently.
  # The manager's well-known bus name may not yet be registered.
  dbus-update-activation-environment XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS || { echo 'activation-environment=broker-import-failed'; return 1; }
  systemctl --user import-environment XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS || { echo 'activation-environment=manager-import-failed'; return 1; }
  manager_env=$(systemctl --user show-environment) || return 1
  verify_activation_manager_environment "$manager_env" || { echo 'activation-environment=manager-readback-mismatch'; return 1; }
  echo 'activation-environment=confirmed'
}
[[ -n ${XDG_SESSION_ID:-} && ${XDG_RUNTIME_DIR:-} == "/run/user/$uid" ]]
[[ $(loginctl show-session "$XDG_SESSION_ID" -p User --value) == "$uid" ]]
[[ $(loginctl show-user "$uid" -p Linger --value) == no && -n $(loginctl show-user "$uid" -p Sessions --value) ]]
prepare_activation_environment "$uid"
busctl --user get-property org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus Features | grep -q '"SystemdActivation"'
# Both the published baseline and candidate require a real Wayland Layer
# Shell compositor and same-user KDE tray watcher. Xvfb cannot provide them.
session_phase=wayland
unset DISPLAY XAUTHORITY WAYLAND_DISPLAY
export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_TYPE=wayland LIBGL_ALWAYS_SOFTWARE=1
kwin_wayland --virtual --socket rqs-acceptance --width 1024 --height 768 > "$HOME/kwin.log" 2>&1 &
kwin_pid=$!
export WAYLAND_DISPLAY=rqs-acceptance
export GTK_A11Y=none GDK_BACKEND=wayland GSK_RENDERER=cairo QT_QPA_PLATFORM=wayland
deadline=$((SECONDS + 45))
while ! [[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]]; do
  kill -0 "$kwin_pid" 2>/dev/null && [[ $SECONDS -lt $deadline ]] || exit 1
  sleep 1
done
protocols=$(timeout 10s wayland-info)
[[ $protocols == *"'zwlr_layer_shell_v1'"* ]]
# Export only the necessary display settings to the real broker and manager.
dbus-update-activation-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE LIBGL_ALWAYS_SOFTWARE GTK_A11Y GDK_BACKEND GSK_RENDERER QT_QPA_PLATFORM
systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE LIBGL_ALWAYS_SOFTWARE GTK_A11Y GDK_BACKEND GSK_RENDERER QT_QPA_PLATFORM
manager_display_env=$(systemctl --user show-environment)
grep -Fxq "WAYLAND_DISPLAY=$WAYLAND_DISPLAY" <<< "$manager_display_env"
session_phase=watcher-activation
# Start the real desktop-session prerequisite only; the two product workers
# below must still be activated by the genuine user D-Bus/systemd.
[[ $(timeout 10s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s org.kde.kded6) == 'b false' ]]
kded6 > "$HOME/kded.log" 2>&1 &
kded_pid=$!
deadline=$((SECONDS + 30))
while :; do
  owner=$(timeout 3s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s org.kde.kded6 2>/dev/null) || exit 1
  [[ $owner == 'b true' ]] && break
  [[ $owner == 'b false' ]] || exit 1
  kill -0 "$kded_pid" 2>/dev/null && [[ $SECONDS -lt $deadline ]] || exit 1
  sleep 1
done
[[ $(timeout 10s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus GetConnectionUnixProcessID s org.kde.kded6) == "u $kded_pid" ]]
# KDED registers its service before constructing Kded (which exports /kded).
# The installed process's bus ownership alone is not control-interface readiness.
# Retry only the explicit missing-object/method startup condition, never a
# failed module load or arbitrary D-Bus errors.
watcher_modules() {
  local deadline=$((SECONDS + $1)) reply
  while :; do
    if reply=$(LC_ALL=C busctl --user --timeout=2 call org.kde.kded6 /kded org.kde.kded6 loadedModules 2>&1); then
      [[ $reply =~ ^as\ [0-9]+(\ .*)?$ ]] || return 1
      printf '%s\n' "$reply"
      return 0
    fi
    case $reply in
      *'No such object path'*|*'Unknown object'*|*'UnknownObject'*|*'Unknown method'*|*'UnknownMethod'*) ;;
      *) return 1 ;;
    esac
    [[ $SECONDS -lt $deadline ]] || return 1
    sleep 1
  done
}
session_phase=watcher-control
modules=$(watcher_modules 15)
session_phase=watcher-load
if [[ $modules != *'"statusnotifierwatcher"'* ]]; then
  [[ $(timeout 10s busctl --user call org.kde.kded6 /kded org.kde.kded6 loadModule s statusnotifierwatcher) == 'b true' ]]
fi
session_phase=watcher-owner
[[ $(timeout 10s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus GetConnectionUnixUser s org.kde.StatusNotifierWatcher) == "u $uid" ]]
[[ $(timeout 10s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus GetConnectionUnixProcessID s org.kde.StatusNotifierWatcher) == "u $kded_pid" ]]
session_phase=watcher-protocol
[[ $(timeout 10s busctl --user get-property org.kde.StatusNotifierWatcher /StatusNotifierWatcher org.kde.StatusNotifierWatcher ProtocolVersion) =~ ^i\ [0-9]+$ ]]
activate() {
  timeout 30s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus StartServiceByName su io.github.morozhenko_apps.RQuickShare.Desktop 0 | grep -Eq '^u [12]$'
  timeout 30s busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus StartServiceByName su io.github.morozhenko_apps.RQuickShare 0 | grep -Eq '^u [12]$'
}
session_phase=baseline-activation
activate
printf 'baseline\n' > "$HOME/ready"
IFS= read -r command < "$HOME/release"
[[ $command == cold ]]
session_phase=cold-activation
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
session_phase=shutdown
timeout 30s systemctl --user stop rquickshare-desktop.service rquickshare-daemon.service
printf 'passed\n' > "$HOME/receipt"
SESSION
chmod 0755 "$scratch/session.sh"
printf -v command 'sudo -n timeout 480s machinectl shell %q /bin/bash %q' "$account@.host" "$scratch/session.sh"
script -q -e -c "$command" /dev/null </dev/null >/dev/null 2>&1 &
session_pid=$!
read_phase() { sudo -n timeout 150s bash -c 'IFS= read -r received < "$1"; [[ $received == "$2" ]]' _ "$home/ready" "$1"; }
release_phase() { sudo -n timeout 10s bash -c 'printf "%s\n" "$2" > "$1"' _ "$home/release" "$1"; }
manager() { sudo -n systemctl --no-ask-password --user --machine="$account@.host" "$@"; }
broker() { sudo -n -u "$account" env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$created_uid/bus" busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus "$@"; }
worker_failure() {
  if [[ $2 == report ]]; then printf 'worker-%s=%s\n' "$1" "$3" >&2; fi
}
observe_worker() {
  local role=$1 detail=${2:-quiet} unit executable bus state result pid owner installed observed reply
  unit=rquickshare-$role.service
  case $role in
    desktop) executable=/usr/bin/rquickshare; bus=io.github.morozhenko_apps.RQuickShare.Desktop ;;
    daemon) executable=/usr/libexec/rquickshare-daemon; bus=io.github.morozhenko_apps.RQuickShare ;;
    *) return 1 ;;
  esac
  state=$(manager show "$unit" -p ActiveState --value 2>/dev/null) || { worker_failure "$role" "$detail" state-unavailable; return 1; }
  case $state in
    active) ;;
    inactive|failed|activating|deactivating|reloading|maintenance)
      worker_failure "$role" "$detail" "state-$state"
      result=$(manager show "$unit" -p Result --value 2>/dev/null) || result=unavailable
      case $result in
        success|resources|protocol|timeout|exit-code|signal|core-dump|watchdog|start-limit-hit|oom-kill) ;;
        *) result=unknown ;;
      esac
      worker_failure "$role" "$detail" "result-$result"; return 1 ;;
    *) worker_failure "$role" "$detail" state-unknown; return 1 ;;
  esac
  [[ $(manager show "$unit" -p FragmentPath --value 2>/dev/null) == "/usr/lib/systemd/user/$unit" ]] || { worker_failure "$role" "$detail" unit-fragment; return 1; }
  local dropins
  dropins=$(manager show "$unit" -p DropInPaths --value 2>/dev/null) || { worker_failure "$role" "$detail" dropins-unavailable; return 1; }
  [[ -z $dropins ]] || { worker_failure "$role" "$detail" unit-dropins; return 1; }
  pid=$(manager show "$unit" -p MainPID --value 2>/dev/null) || { worker_failure "$role" "$detail" pid-unavailable; return 1; }
  [[ $pid =~ ^[1-9][0-9]*$ ]] || { worker_failure "$role" "$detail" pid-invalid; return 1; }
  owner=$(sudo -n stat -c '%u' "/proc/$pid" 2>/dev/null) || { worker_failure "$role" "$detail" process-unavailable; return 1; }
  [[ $owner == "$created_uid" ]] || { worker_failure "$role" "$detail" process-owner; return 1; }
  owner=$(sudo -n stat -Lc '%u' "/proc/$pid/exe" 2>/dev/null) || { worker_failure "$role" "$detail" executable-unavailable; return 1; }
  [[ $owner == 0 ]] || { worker_failure "$role" "$detail" executable-owner; return 1; }
  installed=$(stat -Lc '%d:%i' "$executable" 2>/dev/null) || { worker_failure "$role" "$detail" installed-unavailable; return 1; }
  observed=$(sudo -n stat -Lc '%d:%i' "/proc/$pid/exe" 2>/dev/null) || { worker_failure "$role" "$detail" executable-unavailable; return 1; }
  [[ $installed == "$observed" ]] || { worker_failure "$role" "$detail" executable-stale; return 1; }
  reply=$(broker GetConnectionUnixProcessID s "$bus" 2>/dev/null) || { worker_failure "$role" "$detail" bus-owner-unavailable; return 1; }
  [[ $reply == "u $pid" ]] || { worker_failure "$role" "$detail" bus-owner-mismatch; return 1; }
  if [[ $detail == report ]]; then printf 'worker-%s=match\n' "$role" >&2; fi
  printf '%s\n' "$pid"
}
workers() {
  local role
  for role in desktop daemon; do
    observe_worker "$role" || return 1
  done
}
installed_images() {
  stat -Lc '%d:%i' /usr/bin/rquickshare /usr/libexec/rquickshare-daemon
}
images_replaced() {
  local old=$1 new=$2 old_desktop old_daemon new_desktop new_daemon
  [[ $(wc -l <<< "$old") == 2 && $(wc -l <<< "$new") == 2 ]] || return 1
  old_desktop=${old%%$'\n'*}; old_daemon=${old#*$'\n'}
  new_desktop=${new%%$'\n'*}; new_daemon=${new#*$'\n'}
  local image
  for image in "$old_desktop" "$old_daemon" "$new_desktop" "$new_daemon"; do
    [[ $image =~ ^[0-9]+:[1-9][0-9]*$ ]] || return 1
  done
  [[ $old_desktop != "$new_desktop" && $old_daemon != "$new_daemon" ]]
}

# These diagnostic projections accept only the fixed contract shape and emit no
# identifiers, file paths, tokens, names, counts or uncontrolled strings.
classify_idle_settings() {
  jq -er '
    select(.type == "(sbybtsyiysbtbbysssy)") | .data | select(type == "array" and length == 1) | .[0] |
    select(type == "array" and length == 19 and
      (.[1]|type == "boolean") and (.[3]|type == "boolean") and
      (.[12]|type == "boolean") and (.[13]|type == "boolean") and
      (.[14]|type == "number" and . >= 0 and . <= 4 and floor == .)) |
    "settings-available=\(.[1])", "settings-configured=\(.[3])",
    "settings-running=\(.[12])", "settings-restart-required=\(.[13])", "settings-error=\(.[14])"
  ' 2>/dev/null
}
classify_idle_snapshot() {
  jq -er '
    select(.type == "sstsbuutuuu") | .data |
    select(type == "array" and length == 11 and
      (.[3] == "running" or .[3] == "draining" or .[3] == "stopped") and
      (.[4]|type == "boolean") and all(.[5,6,7,9,10]; type == "number" and . >= 0 and floor == .)) |
    "snapshot-lifecycle=\(.[3])", "snapshot-synchronized=\(.[4])",
    "snapshot-resources-empty=\(.[5] == 0 and .[6] == 0 and .[7] == 0)",
    "snapshot-selections-empty=\(.[9] == 0)", "snapshot-transfers-empty=\(.[10] == 0)"
  ' 2>/dev/null
}
report_idle_readiness() {
  # Inspect the exact files as the actual session user; never print their bytes.
  sudo -n -u "$account" bash -s <<'READINESS' || echo 'readiness-input=unavailable'
set -u
cd / || exit 1
manifest=usr/share/rquickshare-native/ready-v1.sha256
receipt=var/lib/rquickshare-native/ready-v1.sha256
for file in "$manifest" "$receipt" usr/bin/rquickshare usr/libexec/rquickshare-daemon; do
  if [[ ! -f $file || -L $file || ! -r $file ]]; then echo 'readiness-input=unreadable'; exit 0; fi
  meta=$(stat -c '%u:%a:%h' "$file" 2>/dev/null) || exit 1
  case $file in
    "$manifest"|"$receipt")
      [[ $meta == 0:644:1 && $(stat -c '%s' "$file" 2>/dev/null) -le 256 ]] || { echo 'readiness-input=manifest-metadata'; exit 0; } ;;
    *) [[ $meta == 0:755:1 ]] || { echo 'readiness-input=worker-metadata'; exit 0; } ;;
  esac
done
cmp -s "$manifest" "$receipt" || { echo 'readiness-input=receipt-mismatch'; exit 0; }
[[ $(head -n 1 "$manifest") == 'rquickshare-ready-v1 1.0.3-2' ]] || { echo 'readiness-input=wrong-generation'; exit 0; }
# Hash the complete actual files, exactly as the production readiness contract.
actual=$(printf 'rquickshare-ready-v1 1.0.3-2\n'; sha256sum -- usr/bin/rquickshare usr/libexec/rquickshare-daemon) || exit 1
cmp -s "$manifest" <(printf '%s\n' "$actual") || { echo 'readiness-input=hash-mismatch'; exit 0; }
echo 'readiness-input=match'
READINESS
}
report_idle_worker_path() {
  local role=$1 expected pid path
  case $role in desktop) expected=/usr/bin/rquickshare;; daemon) expected=/usr/libexec/rquickshare-daemon;; *) return 1;; esac
  pid=$(manager show "rquickshare-$role.service" -p MainPID --value 2>/dev/null) || pid=
  if [[ ! $pid =~ ^[1-9][0-9]*$ ]] || [[ $(sudo -n stat -c '%u' "/proc/$pid" 2>/dev/null) != "$created_uid" ]]; then
    echo "worker-$role-path=unavailable"; return 0
  fi
  path=$(sudo -n readlink "/proc/$pid/exe" 2>/dev/null) || path=
  case $path in
    "$expected") echo "worker-$role-path=installed";;
    "$expected (deleted)") echo "worker-$role-path=deleted";;
    '') echo "worker-$role-path=unavailable";;
    *) echo "worker-$role-path=other";;
  esac
}
report_idle_daemon_state() {
  local service=io.github.morozhenko_apps.RQuickShare pid reply unique json
  pid=$(manager show rquickshare-daemon.service -p MainPID --value 2>/dev/null) || pid=
  if [[ ! $pid =~ ^[1-9][0-9]*$ ]] || [[ $(sudo -n stat -c '%u' "/proc/$pid" 2>/dev/null) != "$created_uid" ]]; then
    echo 'idle-state=owner-unverified'; return 0
  fi
  reply=$(broker GetNameOwner s "$service" 2>/dev/null) || reply=
  local owner_pattern='^s ":([0-9]+)\.([0-9]+)"$'
  if [[ ! $reply =~ $owner_pattern ]]; then echo 'idle-state=owner-unverified'; return 0; fi
  unique=":${BASH_REMATCH[1]}.${BASH_REMATCH[2]}"
  # Pin the unique current owner before reading; never activate a service.
  if [[ $(broker GetConnectionUnixProcessID s "$unique" 2>/dev/null) != "u $pid" ]] ||
     [[ $(broker GetConnectionUnixUser s "$unique" 2>/dev/null) != "u $created_uid" ]]; then
    echo 'idle-state=owner-unverified'; return 0
  fi
  if json=$(sudo -n -u "$account" env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$created_uid/bus" \
      busctl --user --auto-start=no --timeout=5s --json=short call "$unique" /io/github/morozhenko_apps/RQuickShare \
      "$service.Settings2" Read 2>/dev/null); then
    printf '%s' "$json" | classify_idle_settings || echo 'settings-read=invalid'
  else echo 'settings-read=unavailable'; fi
  # This is after failure: the temporary busctl caller disconnects immediately,
  # releasing its own snapshot through the existing NameOwnerChanged handling.
  if json=$(sudo -n -u "$account" env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$created_uid/bus" \
      busctl --user --auto-start=no --timeout=5s --json=short call "$unique" /io/github/morozhenko_apps/RQuickShare \
      "$service.Manager2" BeginSnapshot 2>/dev/null); then
    printf '%s' "$json" | classify_idle_snapshot || echo 'snapshot-read=invalid'
  else echo 'snapshot-read=unavailable'; fi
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
echo 'PASS: cold D-Bus activation of both installed candidate workers (virtual Wayland output)'
phase=idle-replacement
before_images=$(installed_images)
# The cold workers are idle in this isolated login. No activation or service
# stop is requested during installation of the later revision.
sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$idle_fixture"
[[ $(dpkg-query -W -f='${db:Status-Status} ${Version}' rquickshare-native) == 'installed 1.0.3-2' ]]
sudo -n cmp /usr/share/rquickshare-native/ready-v1.sha256 /var/lib/rquickshare-native/ready-v1.sha256
[[ $(head -n 1 /usr/share/rquickshare-native/ready-v1.sha256) == 'rquickshare-ready-v1 1.0.3-2' ]]
[[ $(stat -c '%u:%a' /var/lib/rquickshare-native/ready-v1.sha256) == 0:644 ]]
after_images=$(installed_images)
if ! images_replaced "$before_images" "$after_images"; then
  echo 'Later DEB did not replace both executable inodes' >&2; exit 1
fi
deadline=$((SECONDS + 30))
while ! idle_pids=$(workers 2>/dev/null); do
  if [[ $SECONDS -ge $deadline ]]; then
    echo 'Subsequent idle replacement was not confirmed' >&2
    for role in desktop daemon; do
      observe_worker "$role" report >/dev/null || true
      report_idle_worker_path "$role"
    done
    report_idle_readiness
    report_idle_daemon_state
    exit 1
  fi
  sleep 1
done
# exec preserves PID; the new installed inode and current D-Bus owner are
# the authoritative evidence for the subsequent generation.
[[ $(wc -l <<< "$idle_pids") == 2 ]]
[[ $(manager show rquickshare-desktop.service -p UnitFileState --value) == "$login_preference" ]]
echo 'PASS: subsequent idle DEB revision replaced both workers without enabling login startup'
release_phase done
wait "$session_pid"
session_pid=
[[ $(sudo -n cat "$home/receipt") == passed ]]
phase=cleanup
