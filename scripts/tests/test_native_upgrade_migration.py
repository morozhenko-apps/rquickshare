"""Exercise the actual one-time script against an isolated process/manager fixture."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).parents[2] / "native_desktop/packaging/postinst-1.0.3"
DAEMON = "rquickshare-daemon.service"
DESKTOP = "rquickshare-desktop.service"

# All OS interactions in this fixture are synthetic; no real user manager or PID
# receives a request. The script's fixed production PATH/PROC_ROOT remain intact.
MOCK = r"""#!/usr/bin/python3
import os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
base = Path(os.environ["FIXTURE"])
case = os.environ["CASE"]
done = (base / "restarted").exists()
proc = base / "proc"
paths = {"101": "/usr/libexec/rquickshare-daemon", "102": "/usr/bin/rquickshare", "103": "/usr/bin/unrelated"}
def pid_of(path):
    p = Path(path)
    return p.parent.name if p.name == "exe" else p.name
def report():
    with (base / "calls").open("a") as out:
        print(name, *args, file=out)
if name == "readlink":
    pid = pid_of(args[-1])
    path = paths.get(pid)
    if not path:
        sys.exit(1)
    if case == "foreign":
        path = "/usr/bin/unrelated"
    print(path + (" (deleted)" if not done and case != "fresh" else ""))
elif name == "stat":
    fmt, target = args[-2:]
    if target.startswith(str(proc)):
        pid = pid_of(target)
        if pid not in paths:
            sys.exit(1)
        if fmt == "%u":
            print(0 if Path(target).name == "exe" else 1000)
        else:
            print("1:2" if (done and case != "stale_after") or case == "fresh" else "1:1")
    elif target in paths.values():
        print("1:2")
    else:
        sys.exit(1)
elif name == "loginctl":
    report()
    if "--property=State" in args:
        print("closing" if case == "closing" else "active")
    else:
        print("" if case == "logout" else "session-1")
elif name == "getent":
    print("fixture:x:1000:1000::/home/fixture:/bin/sh")
elif name == "policy":
    sys.exit(101 if case == "policy" else 0)
elif name == "systemctl":
    report()
    unit = next(a for a in args if a.endswith(".service"))
    prop = next(a.split("=", 1)[1] for a in args if a.startswith("--property="))
    if prop == "ActiveState":
        print("inactive" if case == "daemon_only" and unit.endswith("desktop.service") else "active")
    elif prop == "FragmentPath":
        print("/home/fixture/local.service" if case == "wrong_fragment" else "/usr/lib/systemd/user/" + unit)
    elif prop == "DropInPaths":
        print("/home/fixture/override.conf" if case == "override" else "")
    elif prop == "MainPID":
        print("103" if case == "wrong_pid" else "102" if unit.endswith("desktop.service") else "101")
    else:
        sys.exit(1)
elif name == "timeout":
    report()
    if case == "timeout":
        sys.exit(124)
    (base / "restarted").touch()
else:
    sys.exit(1)
"""


class NativeUpgradeMigrationTests(unittest.TestCase):
    def execute(self, case="normal", args=("configure", "1.0.2-1"), offline=False):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            proc = base / "proc"
            proc.mkdir()
            for pid in ("101", "102", "103"):
                if case != "daemon_only" or pid != "102":
                    (proc / pid).mkdir()
            bin_dir = base / "bin"
            bin_dir.mkdir()
            for name in ("readlink", "stat", "loginctl", "getent", "systemctl", "timeout", "policy"):
                mock = bin_dir / name
                mock.write_text(MOCK)
                mock.chmod(0o755)
            script = base / "postinst"
            source = SCRIPT.read_text().replace(
                "PATH=/usr/sbin:/usr/bin:/sbin:/bin", f"PATH={bin_dir}:/usr/bin:/bin"
            ).replace("PROC_ROOT=/proc", f"PROC_ROOT={proc}").replace(
                "/usr/sbin/policy-rc.d", str(bin_dir / "policy")
            )
            script.write_text(source)
            env = os.environ | {"FIXTURE": str(base), "CASE": case, "DPKG_ROOT": "/offline" if offline else ""}
            result = subprocess.run(["/bin/sh", str(script), *args], env=env, text=True, capture_output=True, timeout=15)
            calls = (base / "calls").read_text().splitlines() if (base / "calls").exists() else []
            restarts = [line for line in calls if line.startswith("timeout ")]
            return result, calls, restarts

    def test_exact_upgrade_restarts_only_verified_active_package_units_once(self):
        result, calls, restarts = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(restarts), 1)
        self.assertEqual(restarts[0], f"timeout 120s systemctl --no-ask-password --user --machine=fixture@.host --job-mode=fail try-restart {DESKTOP} {DAEMON}")
        self.assertTrue(any("MainPID" in line for line in calls))

    def test_other_versions_install_and_offline_root_do_nothing(self):
        for args, offline in [
            (("configure",), False), (("configure", "1.0.1-1"), False),
            (("configure", "1.0.2-1.debug"), False), (("configure", "1.0.3-1"), False),
            (("abort-upgrade", "1.0.2-1"), False), (("configure", "1.0.2-1"), True),
        ]:
            with self.subTest(args=args, offline=offline):
                result, calls, restarts = self.execute(args=args, offline=offline)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(calls, [])
                self.assertEqual(restarts, [])

    def test_no_stale_package_owner_never_accesses_any_manager(self):
        for case in ("fresh", "foreign"):
            result, calls, restarts = self.execute(case)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls, [])
            self.assertEqual(restarts, [])

    def test_only_active_daemon_restarts_without_enabling_desktop(self):
        result, _, restarts = self.execute("daemon_only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(restarts), 1)
        self.assertTrue(restarts[0].endswith("try-restart " + DAEMON))

    def test_ownership_or_override_mismatch_never_restarts(self):
        for case in ("wrong_fragment", "override", "wrong_pid"):
            result, _, restarts = self.execute(case)
            self.assertNotEqual(result.returncode, 0, case)
            self.assertEqual(restarts, [])

    def test_no_login_or_admin_policy_means_no_restart(self):
        for case in ("logout", "closing", "policy"):
            result, _, restarts = self.execute(case)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(restarts, [])
            self.assertIn("deferred", result.stderr)

    def test_failed_or_unconfirmed_replacement_is_not_reported_successful(self):
        for case in ("timeout", "stale_after"):
            result, _, restarts = self.execute(case)
            self.assertNotEqual(result.returncode, 0, case)
            self.assertEqual(len(restarts), 1)
            self.assertIn("not confirmed", result.stderr)
