"""Semantic workflow and real admission-shell contracts; no product mocks."""
from pathlib import Path
import json
import os
import re
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
TRUSTED_CACHE_WRITER = "${{ github.ref == 'refs/heads/dev' && github.event_name != 'pull_request' }}"


def workflow(name):
    # BaseLoader preserves GitHub's `on` key and treats expressions as strings.
    return yaml.load((ROOT / '.github/workflows' / name).read_text(), Loader=yaml.BaseLoader)


class CIWorkflowPolicyTests(unittest.TestCase):
    def setUp(self):
        self.preflight = workflow('lint.yml')
        self.gtk = workflow('native-gtk-ui.yml')

    def test_fedora_candidate_is_independent_manual_dev_only_lane(self):
        doc = workflow('native-package-smoke.yml')
        self.assertEqual(set(doc['on']), {'workflow_dispatch'})
        target = doc['on']['workflow_dispatch']['inputs']['target']
        self.assertEqual(target['options'], ['ubuntu', 'fedora'])
        self.assertEqual(target['default'], 'ubuntu')
        self.assertIn('inputs.target', doc['concurrency']['group'])
        self.assertEqual(doc['jobs']['native_debian']['if'], "inputs.target == 'ubuntu'")
        job = doc['jobs']['native_fedora']
        self.assertEqual(job['if'], "github.ref == 'refs/heads/dev' && inputs.target == 'fedora'")
        self.assertEqual(job['runs-on'], 'ubuntu-24.04')
        self.assertNotIn('environment', job)
        self.assertEqual(doc['permissions'], {'contents': 'read'})
        commands = "\n".join(step.get("run", "") for step in job["steps"])
        self.assertIn("fedora_release_image.sh prepare native", commands)
        self.assertIn("fedora_release_image.sh cleanup native", commands)
        self.assertEqual(commands.count("--pull=never"), 2)
        self.assertNotIn("quay.io/fedora/fedora", commands)
        for step in job['steps']:
            self.assertNotIn('secrets.', str(step))
            self.assertNotIn('--privileged', str(step))
        upload = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/upload-artifact@'))
        self.assertEqual(upload['with']['retention-days'], '1')
        self.assertIn('.src.rpm', upload['with']['path'])
        self.assertNotIn('.deb', upload['with']['path'])

    def test_native_candidate_transport_is_manual_bounded_and_contains_no_duplicate_package(self):
        doc = workflow('native-package-smoke.yml')
        self.assertEqual(set(doc['on']), {'workflow_dispatch'})
        self.assertEqual(doc['permissions'], {'contents': 'read'})
        job = doc['jobs']['native_debian']
        self.assertEqual(job['runs-on'], 'ubuntu-26.04')
        self.assertEqual(job['timeout-minutes'], '110')
        self.assertNotIn('environment', job)
        checkout = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/checkout@'))
        self.assertEqual(checkout['with']['persist-credentials'], 'false')
        cache = next(step for step in job['steps'] if step.get('uses', '').startswith('Swatinem/rust-cache@'))
        self.assertEqual(cache['with']['save-if'], "${{ github.ref == 'refs/heads/dev' && github.event_name == 'workflow_dispatch' }}")
        artifacts = [step['with'] for step in job['steps'] if step.get('uses', '').startswith('actions/upload-artifact@')]
        self.assertEqual(len(artifacts), 2)
        for artifact in artifacts:
            self.assertEqual(artifact['retention-days'], '1')
            self.assertEqual(artifact['if-no-files-found'], 'error')
        self.assertEqual(artifacts[0]['path'].splitlines(), [
            '${{ runner.temp }}/native-packages/rquickshare-native_*_amd64.deb',
            '${{ runner.temp }}/native-packages/rquickshare-native_*_amd64.deb.sha256',
        ])
        self.assertEqual(artifacts[1]['path'].splitlines(), [
            '${{ runner.temp }}/native-apt-unsigned/linux/Packages',
            '${{ runner.temp }}/native-apt-unsigned/linux/Packages.gz',
            '${{ runner.temp }}/native-apt-unsigned/linux/Release',
        ])
        self.assertNotIn('${{ secrets.', str(job))

    def test_candidate_contract_tests_use_the_complete_pinned_ci_environment(self):
        steps = workflow('native-package-smoke.yml')['jobs']['native_debian']['steps']
        commands = '\n'.join(step.get('run', '') for step in steps)
        python = '"$RUNNER_TEMP/native-publication-python/bin/python"'
        self.assertIn(python + ' -m pip install -r scripts/requirements-ci.txt', commands)
        self.assertNotIn(python + ' -m pip install -r scripts/requirements-r2.txt', commands)
        self.assertIn(python + " -m unittest discover -s scripts/tests -p 'test_native_*.py'", commands)
        ci = (ROOT / 'scripts/requirements-ci.txt').read_text().splitlines()
        self.assertIn('-r requirements-r2.txt', ci)
        self.assertIn('PyYAML==6.0.3', ci)
        runtime = (ROOT / 'scripts/requirements-r2.txt').read_text().lower()
        self.assertNotIn('pyyaml', runtime)

    def test_installed_session_probe_is_hosted_only_and_requires_real_login_evidence(self):
        doc = workflow('native-sandbox-capability.yml')
        self.assertEqual(doc['permissions'], {'contents': 'read'})
        jobs = doc['jobs']
        self.assertEqual(set(jobs), {'bubblewrap', 'installed-session', 'installed-migration'})
        native = jobs['installed-session']
        self.assertEqual(native['runs-on'], 'ubuntu-26.04')
        self.assertEqual(native['timeout-minutes'], '10')
        self.assertNotIn('environment', native)
        commands = '\n'.join(step['run'] for step in native['steps'])
        for required in ('github-hosted', 'machinectl shell', 'show-session', 'show-user',
                         '-p Linger --value', 'SystemdActivation', '--user --machine=',
                         'timeout 30s', 'receipt', 'userdel'):
            self.assertIn(required, commands)
        for forbidden in ('enable-linger', 'dbus-run-session', 'dpkg -i', 'snap install',
                          'rquickshare-native_', '${{ secrets.', 'continue-on-error'):
            self.assertNotIn(forbidden, commands)
        for step in native['steps']:
            self.assertNotIn('continue-on-error', step)
            subprocess.run(['bash', '-n'], input=step['run'], text=True, check=True)
        session = native['steps'][1]['run'].split("<<'SESSION'\n", 1)[1].split('\nSESSION\n', 1)[0]
        subprocess.run(['bash', '-n'], input=session, text=True, check=True)

    def test_installed_migration_is_manual_hosted_exact_and_has_no_release_permissions(self):
        doc = workflow('native-sandbox-capability.yml')
        jobs = doc['jobs']
        self.assertEqual(set(doc['on']['workflow_dispatch']['inputs']), {'artifact_id', 'candidate_sha256', 'baseline_sha256', 'watcher_only', 'watcher_launch'})
        job = jobs['installed-migration']
        self.assertEqual(job['if'], "github.event_name == 'workflow_dispatch' && inputs.artifact_id != '' && !inputs.watcher_only")
        self.assertEqual(jobs['bubblewrap']['if'], "github.event_name != 'workflow_dispatch' || (inputs.artifact_id == '' && !inputs.watcher_only)")
        self.assertEqual(jobs['installed-session']['if'], "github.event_name != 'workflow_dispatch' || inputs.artifact_id == '' || inputs.watcher_only")
        watcher = doc['on']['workflow_dispatch']['inputs']['watcher_only']
        self.assertEqual(watcher['type'], 'boolean')
        self.assertEqual(watcher['default'], 'false')
        launch = doc['on']['workflow_dispatch']['inputs']['watcher_launch']
        self.assertEqual(launch['type'], 'choice')
        self.assertEqual(launch['default'], 'supervised')
        self.assertEqual(launch['options'], ['activation', 'supervised'])
        commands = '\n'.join(step['run'] for step in jobs['installed-session']['steps'])
        for marker in ('kwin_wayland --virtual', 'zwlr_layer_shell_v1', 'StartServiceByName org.kde.kded6',
                       'watcher-probe=activation-confirmed', 'activation-timeout', 'service-missing',
                       'service-launch-failed', 'unexpected-activation-reply', 'timeout 160s',
                       'gdbus call --session', 'Spawn.ExecFailed', 'child-exited',
                       'watcher-probe=watcher-confirmed', 'GetConnectionUnixUser',
                       'ProtocolVersion', 'finish_watcher', 'qt-display-unavailable',
                       'qpa-dependencies-confirmed', 'dpkg -L libqt6waylandclient6',
                       'qt-platform-plugin-not-discovered', 'qt-platform-library-loaded',
                       'QT_DEBUG_PLUGINS=1 kded6',
                       'GetConnectionUnixProcessID s org.kde.kded6',
                       'supervised-start-confirmed', 'watcher-process-mismatch',
                       'wait_owned_user_exit', 'ps -eo uid=,ruid='):
            self.assertIn(marker, commands)
        self.assertNotIn('echo "$reply"', commands)
        self.assertEqual(job['runs-on'], 'ubuntu-26.04')
        self.assertEqual(job['timeout-minutes'], '25')
        self.assertEqual(job['permissions'], {'contents': 'read', 'actions': 'read'})
        self.assertNotIn('environment', job)
        commands = '\n'.join(step.get('run', '') for step in job['steps'])
        for expected in ('github-hosted', 'refs/heads/dev', 'git merge-base --is-ancestor', 'git diff --quiet',
                         'native-package-smoke.yml', '--package-sha256', '.workflow_run.head_repository_id',
                         'kwin-wayland plasma-workspace kded6 wayland-utils',
                         'native_installed_candidate.py', 'native_candidate_acquire.py --version 1.0.2-1',
                         'ci-native-installed-migration.sh', 'BASELINE_SHA'):
            self.assertIn(expected, commands)
        self.assertNotIn('${{ secrets.', str(job))
        self.assertNotIn('continue-on-error', str(job))
        for step in job['steps']:
            if step.get('run'):
                subprocess.run(['bash', '-n'], input=step['run'], text=True, check=True)
        script = ROOT / 'scripts/ci-native-installed-migration.sh'
        source = script.read_text()
        subprocess.run(['bash', '-n', str(script)], check=True)
        session = source.split("<<'SESSION'\n", 1)[1].split('\nSESSION\n', 1)[0]
        subprocess.run(['bash', '-n'], input=session, text=True, check=True)
        for expected in ('GITHUB_ACTIONS', 'github-hosted', 'machinectl shell', 'kwin_wayland --virtual', 'zwlr_layer_shell_v1', 'SystemdActivation',
                         'GDK_BACKEND=wayland', 'org.kde.kded6 loadModule', 'GetConnectionUnixUser',
                         'org.kde.StatusNotifierWatcher', 'dbus-update-activation-environment', 'systemctl --user import-environment',
                         'StartServiceByName', 'NameHasOwner', 'GetConnectionUnixProcessID',
                         'MainPID', 'FragmentPath', 'DropInPaths', 'ready-v1.sha256', 'UnitFileState',
                         'apt-get install', 'dpkg --purge', 'receipt',
                         'wait_owned_user_exit', 'ps -eo uid=,ruid=',
                         'kded6 > "$HOME/kded.log"', 'GetConnectionUnixProcessID s org.kde.StatusNotifierWatcher'):
            self.assertIn(expected, source)
        self.assertNotIn('StartServiceByName su org.kde.kded6', source)
        for bus_name in ('io.github.morozhenko_apps.RQuickShare', 'io.github.morozhenko_apps.RQuickShare.Desktop'):
            self.assertIn(f'StartServiceByName su {bus_name} 0', source)
        for forbidden in ('enable-linger', 'dbus-run-session', 'systemctl --user start', 'policy-rc.d', 'kill -9', 'xvfb-run', 'GDK_BACKEND=x11', '--preview'):
            self.assertNotIn(forbidden, source)

    def test_given_cold_workers_when_installing_idle_revision_then_require_unassisted_replacement(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        phase = source.split('\nphase=idle-replacement\n', 1)[1].split('\nrelease_phase done\n', 1)[0]
        for expected in ('apt-get install', 'installed 1.0.3-2', 'rquickshare-ready-v1 1.0.3-2',
                         'cmp /usr/share/rquickshare-native/ready-v1.sha256', 'idle_pids=$(workers',
                         'before_images=$(installed_images)', 'after_images=$(installed_images)',
                         'images_replaced', 'observe_worker "$role" report', 'UnitFileState', '$login_preference',
                         'PASS: subsequent idle DEB revision replaced both workers'):
            self.assertIn(expected, phase)
        for forbidden in ('StartServiceByName', 'release_phase cold', 'systemctl --user', 'manager stop',
                          'manager restart', 'kill ', 'start-service', '$cold_pids !=', 'grep -Fxq'):
            self.assertNotIn(forbidden, phase)
        self.assertIn('derive_idle_revision', source)
        self.assertLess(source.index('phase=idle-fixture'), source.index('phase=baseline-install'))

    def test_given_old_and_installed_images_when_both_changed_then_accept_without_pid_requirement(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        helper = 'images_replaced() {' + source.split('images_replaced() {', 1)[1].split('\nread_phase baseline', 1)[0]
        for old, new, expected in (
            ('1:2\n1:3', '1:4\n1:5', 0),
            ('1:2\n1:3', '1:2\n1:5', 1), ('1:2\n1:3', '1:4\n1:3', 1),
            ('1:2\n1:3', '1:2\n1:3', 1), ('1:2', '1:4\n1:5', 1),
            ('1:2\n1:3', '', 1), ('1:2\n1:3', '1:4\n1:5\n1:6', 1),
            ('1:2\n1:3', '1:0\n1:5', 1), ('1:2\n1:3', 'PRIVATE_FIXTURE\n1:5', 1),
        ):
            with self.subTest(old=old, new=new):
                result = subprocess.run(['bash', '-c', 'set -Eeuo pipefail\n' + helper + '\nimages_replaced "$OLD" "$NEW"'],
                                        env={**os.environ, 'OLD': old, 'NEW': new}, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, expected)
                self.assertEqual(result.stdout + result.stderr, '')

    def test_given_worker_observations_when_gate_fails_then_diagnose_without_private_values(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        helper = 'worker_failure() {' + source.split('worker_failure() {', 1)[1].split('\ninstalled_images() {', 1)[0]
        fake = r'''
set -Eeuo pipefail
created_uid=1000
manager() {
    local field=$4
    case $field in
        ActiveState) case $SCENARIO in state-unavailable) return 1;; state-inactive) echo inactive;; state-failed) echo failed;; state-unknown) echo PRIVATE_FIXTURE;; *) echo active;; esac;;
        Result) if [[ $SCENARIO == state-failed ]]; then echo exit-code; else echo PRIVATE_FIXTURE; fi;;
        FragmentPath) if [[ $SCENARIO == unit-fragment ]]; then echo PRIVATE_FIXTURE; else echo "/usr/lib/systemd/user/$2"; fi;;
        DropInPaths) case $SCENARIO in dropins-unavailable) return 1;; unit-dropins) echo PRIVATE_FIXTURE;; esac;;
        MainPID) case $SCENARIO in pid-unavailable) return 1;; pid-invalid) echo PRIVATE_FIXTURE;; *) echo 321;; esac;;
    esac
    return 0
}
stat() { if [[ $SCENARIO == installed-unavailable ]]; then return 1; fi; echo 1:5; }
sudo() {
    case $4:$5 in
        %u:/proc/321) case $SCENARIO in process-unavailable) return 1;; process-owner) echo 1001;; *) echo 1000;; esac;;
        %u:/proc/321/exe) case $SCENARIO in executable-unavailable) return 1;; executable-owner) echo 1000;; *) echo 0;; esac;;
        %d:%i:/proc/321/exe) if [[ $SCENARIO == executable-stale ]]; then echo 1:2; else echo 1:5; fi;;
        *) return 1;;
    esac
}
broker() { case $SCENARIO in bus-owner-unavailable) return 1;; bus-owner-mismatch) echo 'u 322';; *) echo 'u 321';; esac; }
'''
        cases = ('match', 'state-unavailable', 'state-inactive', 'state-failed', 'state-unknown', 'unit-fragment',
                 'dropins-unavailable', 'unit-dropins', 'pid-unavailable', 'pid-invalid', 'process-unavailable',
                 'process-owner', 'executable-unavailable', 'executable-owner', 'installed-unavailable',
                 'executable-stale', 'bus-owner-unavailable', 'bus-owner-mismatch')
        for role in ('desktop', 'daemon'):
            for scenario in cases:
                for detail in ('quiet', 'report'):
                    with self.subTest(role=role, scenario=scenario, detail=detail):
                        result = subprocess.run(['bash', '-c', fake + helper + '\nobserve_worker "$ROLE" "$DETAIL"'],
                                                env={**os.environ, 'ROLE': role, 'SCENARIO': scenario, 'DETAIL': detail},
                                                capture_output=True, text=True, timeout=5)
                        self.assertEqual(result.returncode, 0 if scenario == 'match' else 1)
                        self.assertEqual(result.stdout.strip(), '321' if scenario == 'match' else '')
                        expected = [f'worker-{role}={scenario}'] if detail == 'report' else []
                        if detail == 'report' and scenario in ('state-inactive', 'state-failed'):
                            expected.append(f'worker-{role}=result-' + ('exit-code' if scenario == 'state-failed' else 'unknown'))
                        self.assertEqual(result.stderr.splitlines(), expected)
                        self.assertNotIn('PRIVATE_FIXTURE', result.stdout + result.stderr)

    def test_given_idle_admission_replies_when_classified_then_only_fixed_values_leave_the_probe(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        settings = 'classify_idle_settings() {' + source.split('classify_idle_settings() {', 1)[1].split('\nclassify_idle_snapshot() {', 1)[0]
        snapshot = 'classify_idle_snapshot() {' + source.split('classify_idle_snapshot() {', 1)[1].split('\nreport_idle_readiness() {', 1)[0]
        private = 'PRIVATE_FIXTURE'
        settings_data = [private, True, 0, True, 1, private, 0, -1, 0, private, False, 0, True, False, 4, private, private, private, 2]
        state_data = [private, private, 1, 'running', True, 0, 0, 0, 7, 0, 0]
        cases = [
            (settings, 'classify_idle_settings', '(sbybtsyiysbtbbysssy)', [settings_data],
             ['settings-available=true', 'settings-configured=true', 'settings-running=true', 'settings-restart-required=false', 'settings-error=4']),
            (settings, 'classify_idle_settings', '(sbybtsyiysbtbbysssy)', [settings_data[:14] + [5] + settings_data[15:]], None),
            (settings, 'classify_idle_settings', '(sbybtsyiysbtbbysssy)', [settings_data[:3] + [private] + settings_data[4:]], None),
            (settings, 'classify_idle_settings', 'wrong', [settings_data], None),
            (settings, 'classify_idle_settings', '(sbybtsyiysbtbbysssy)', [settings_data[:-1]], None),
            (snapshot, 'classify_idle_snapshot', 'sstsbuutuuu', state_data,
             ['snapshot-lifecycle=running', 'snapshot-synchronized=true', 'snapshot-resources-empty=true', 'snapshot-selections-empty=true', 'snapshot-transfers-empty=true']),
            (snapshot, 'classify_idle_snapshot', 'sstsbuutuuu', [private, private, 1, 'draining', False, 2, 1, 1, 5, 1, 2],
             ['snapshot-lifecycle=draining', 'snapshot-synchronized=false', 'snapshot-resources-empty=false', 'snapshot-selections-empty=false', 'snapshot-transfers-empty=false']),
            (snapshot, 'classify_idle_snapshot', 'sstsbuutuuu', state_data[:3] + [private] + state_data[4:], None),
            (snapshot, 'classify_idle_snapshot', 'sstsbuutuuu', state_data[:5] + [-1] + state_data[6:], None),
            (snapshot, 'classify_idle_snapshot', 'sstsbuutuuu', state_data[:-1], None),
            (snapshot, 'classify_idle_snapshot', 'wrong', state_data, None),
        ]
        for helper, command, signature, data, expected in cases:
            with self.subTest(command=command, signature=signature, expected=expected):
                result = subprocess.run(['bash', '-c', 'set -Eeuo pipefail\n' + helper + '\n' + command],
                                        input=json.dumps({'type': signature, 'data': data}), capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode == 0, expected is not None)
                self.assertEqual(result.stdout.splitlines(), expected or [])
                self.assertEqual(result.stderr, '')
                self.assertNotIn(private, result.stdout)

    def test_given_current_broker_owner_when_observed_then_only_verified_unique_owner_is_queried(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        settings = 'classify_idle_settings() {' + source.split('classify_idle_settings() {', 1)[1].split('\nclassify_idle_snapshot() {', 1)[0]
        snapshot = 'classify_idle_snapshot() {' + source.split('classify_idle_snapshot() {', 1)[1].split('\nreport_idle_readiness() {', 1)[0]
        probe = 'report_idle_daemon_state() {' + source.split('report_idle_daemon_state() {', 1)[1].split('\nread_phase baseline', 1)[0]
        mock = r'''
set -Eeuo pipefail
created_uid=1000
account=synthetic
manager() { echo 321; }
broker() {
    case $1 in
        GetNameOwner) if [[ $SCENARIO == malformed ]]; then echo 'PRIVATE_FIXTURE'; else echo 's ":1.123"'; fi;;
        GetConnectionUnixProcessID) [[ $3 == :1.123 ]] || return 1; if [[ $SCENARIO == pid-mismatch ]]; then echo 'u 322'; else echo 'u 321'; fi;;
        GetConnectionUnixUser) [[ $3 == :1.123 ]] || return 1; if [[ $SCENARIO == uid-mismatch ]]; then echo 'u 1001'; else echo 'u 1000'; fi;;
        *) return 1;;
    esac
}
sudo() {
    if [[ $2 == stat ]]; then echo 1000; return; fi
    [[ $* == *'--auto-start=no --timeout=5s --json=short call :1.123 '* ]] || return 1
    if [[ ${*: -1} == Read ]]; then printf '%s' "$SETTINGS"; elif [[ ${*: -1} == BeginSnapshot ]]; then printf '%s' "$SNAPSHOT"; else return 1; fi
}
'''
        settings_data = ['PRIVATE_FIXTURE', True, 0, True, 1, 'PRIVATE_FIXTURE', 0, -1, 0, 'PRIVATE_FIXTURE', False, 0, True, False, 0, '', '', '', 2]
        state_data = ['PRIVATE_FIXTURE', 'PRIVATE_FIXTURE', 1, 'running', True, 0, 0, 0, 0, 0, 0]
        for scenario in ('match', 'malformed', 'pid-mismatch', 'uid-mismatch'):
            with self.subTest(scenario=scenario):
                result = subprocess.run(['bash', '-c', '\n'.join((mock, settings, snapshot, probe, 'report_idle_daemon_state'))],
                                        env={**os.environ, 'SCENARIO': scenario,
                                             'SETTINGS': json.dumps({'type': '(sbybtsyiysbtbbysssy)', 'data': [settings_data]}),
                                             'SNAPSHOT': json.dumps({'type': 'sstsbuutuuu', 'data': state_data})},
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                expected = ['settings-available=true', 'settings-configured=true', 'settings-running=true', 'settings-restart-required=false', 'settings-error=0',
                            'snapshot-lifecycle=running', 'snapshot-synchronized=true', 'snapshot-resources-empty=true', 'snapshot-selections-empty=true', 'snapshot-transfers-empty=true'] if scenario == 'match' else ['idle-state=owner-unverified']
                self.assertEqual(result.stdout.splitlines(), expected)
                self.assertNotIn('PRIVATE_FIXTURE', result.stdout)

    def test_given_failed_idle_replacement_when_diagnosing_then_use_existing_unique_owner_only(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        probe = source.split('report_idle_daemon_state() {', 1)[1].split('\nread_phase baseline', 1)[0]
        for marker in ('GetNameOwner', 'GetConnectionUnixProcessID', 'GetConnectionUnixUser', '$created_uid',
                       '--auto-start=no', '--timeout=5s', 'call "$unique"', 'Settings2" Read', 'Manager2" BeginSnapshot',
                       'classify_idle_settings', 'classify_idle_snapshot'):
            self.assertIn(marker, probe)
        for forbidden in ('StartServiceByName', ' Restart ', ' Reload ', ' Show ', 'echo "$json"'):
            self.assertNotIn(forbidden, probe)
        phase = source.split('\nphase=idle-replacement\n', 1)[1].split('\nrelease_phase done\n', 1)[0]
        failure = phase.split('if [[ $SECONDS -ge $deadline ]]; then', 1)[1].split('exit 1', 1)[0]
        for marker in ('report_idle_readiness', 'report_idle_daemon_state', 'report_idle_worker_path'):
            self.assertIn(marker, failure)
            self.assertEqual(phase.count(marker), 1)

    def test_given_user_manager_environment_when_verified_then_require_exact_runtime_and_bus_values(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        probe = '\n'.join(step['run'] for step in workflow('native-sandbox-capability.yml')['jobs']['installed-session']['steps'])
        self.assertIn('trap finish_login EXIT', probe)
        self.assertIn('activation-environment=manager-readback-mismatch', probe)
        for text_source in (source, probe):
            helper = 'verify_activation_manager_environment() {' + text_source.split('verify_activation_manager_environment() {', 1)[1].split('prepare_activation_environment() {', 1)[0].rstrip()
            preparation = 'prepare_activation_environment() {' + text_source.split('prepare_activation_environment() {', 1)[1].split('prepare_activation_environment "$uid"', 1)[0]
            self.assertIn('[[ $runtime_owner == "$uid:700" ]] || { echo ', preparation)
            self.assertIn('runtime-owner-invalid', preparation)
            self.assertIn('[[ $bus_owner == "$uid" ]] || { echo ', preparation)
            self.assertIn('bus-owner-invalid', preparation)
            self.assertIn('loginctl show-user "$uid" -p Service --value', preparation)
            self.assertIn('$XDG_RUNTIME_DIR/systemd/private', preparation)
            self.assertIn('manager-socket-owner-invalid', preparation)
            self.assertIn('systemctl show "user@$uid.service" -p MainPID --value', preparation)
            self.assertIn('/proc/$manager_pid', preparation)
            self.assertLess(preparation.index('manager-process-owner-invalid'), preparation.index('dbus-update-activation-environment XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS'))
            self.assertIn('systemctl --user import-environment XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS', preparation)
            self.assertNotIn('GetConnectionUnixUser s org.freedesktop.systemd1', preparation)
            self.assertIn('verify_activation_manager_environment "$manager_env"', preparation)
            cases = (
                ('XDG_RUNTIME_DIR=/run/user/1000\nDBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus', 0),
                ('XDG_RUNTIME_DIR=/run/user/1001\nDBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus', 1),
                ('XDG_RUNTIME_DIR=/run/user/1000', 1),
                ('DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus', 1),
                ('XDG_RUNTIME_DIR=/run/user/1000\nDBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1001/bus', 1),
                ('XDG_RUNTIME_DIR=/run/user/1000-other\nDBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus', 1),
            )
            for manager_env, expected in cases:
                with self.subTest(expected=expected, fixture=manager_env):
                    result = subprocess.run(['bash', '-c', 'set -Eeuo pipefail\n' + helper + '\nverify_activation_manager_environment "$MANAGER_ENV"'],
                                            env={**os.environ, 'MANAGER_ENV': manager_env,
                                                 'XDG_RUNTIME_DIR': '/run/user/1000',
                                                 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/user/1000/bus'},
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, expected)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr, '')

    def test_given_installed_worker_failure_when_classifying_journal_then_emit_only_fixed_categories(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        helper = 'classify_startup_journal() {' + source.split('classify_startup_journal() {', 1)[1].split('cleanup() {', 1)[0].rstrip()
        cases = (
            ('daemon', '', 'journal-daemon=empty'),
            ('daemon', '-- No entries --', 'journal-daemon=empty'),
            ('daemon', 'Native startup error: Owner', 'journal-daemon=owner'),
            ('daemon', 'Native startup error: Address', 'journal-daemon=address'),
            ('daemon', 'Native startup error: Bus(Transport)', 'journal-daemon=bus-transport'),
            ('daemon', 'Native startup error: Bus(Runtime(CoreUnavailable))', 'journal-daemon=bus-runtime'),
            ('daemon', 'Native startup error: NativeSettings(UnsafeStorage)', 'journal-daemon=native-settings'),
            ('daemon', 'Native startup error: Owner\nNative startup error: Owner', 'journal-daemon=owner'),
            ('daemon', 'Native startup error: Settings(PRIVATE_FIXTURE)', 'journal-daemon=settings'),
            ('desktop', 'rQuickShare Native: Missing session runtime directory', 'journal-desktop=missing-runtime-directory'),
            ('desktop', 'rQuickShare Native: Invalid session bus address', 'journal-desktop=invalid-bus-address'),
            ('desktop', 'rQuickShare Native: GTK display is unavailable', 'journal-desktop=display-unavailable'),
            ('desktop', 'rQuickShare Native: GTK display is unavailable. Start rQuickShare in an active Wayland session with Layer Shell.', 'journal-desktop=display-unavailable'),
            ('desktop', 'rQuickShare Native: A native Wayland display is required. Use a Wayland session and GTK Wayland backend, not X11 or XWayland.', 'journal-desktop=wayland-required'),
            ('desktop', 'rQuickShare Native: This Wayland compositor does not support Layer Shell (zwlr_layer_shell_v1). Use a supported Wayland compositor, such as KDE Plasma Wayland.', 'journal-desktop=unsupported-layer-shell'),
            ('desktop', 'rQuickShare Native: This desktop does not support GTK4 Layer Shell. Use --preview only for review.', 'journal-desktop=unsupported-layer-shell'),
            ('desktop', 'rQuickShare Native: KDE tray watcher unavailable or changed', 'journal-desktop=tray-unavailable'),
            ('desktop', 'rQuickShare Native: Cannot observe desktop privacy state', 'journal-desktop=privacy-state-unavailable'),
            ('desktop', 'rQuickShare Native: Another panel owns the desktop service or registration failed', 'journal-desktop=registration'),
            ('desktop', 'rQuickShare Native: Desktop service connection lost. Restart the panel.', 'journal-desktop=desktop-connection-lost'),
            ('desktop', 'rQuickShare Native: Tray watcher changed. Restart the panel.', 'journal-desktop=tray-changed'),
            ('desktop', 'Cannot start the updated native desktop: PRIVATE_FIXTURE', 'journal-desktop=desktop-exec-failed'),
            ('daemon', 'Cannot start the updated native daemon: PRIVATE_FIXTURE', 'journal-daemon=daemon-exec-failed'),
            ('desktop', 'Native startup error: Owner', 'journal-desktop=unclassified'),
            ('daemon', 'unrelated PRIVATE_FIXTURE payload', 'journal-daemon=unclassified'),
        )
        for role, journal, expected in cases:
            with self.subTest(role=role, expected=expected):
                result = subprocess.run(['bash', '-c', 'set -Eeuo pipefail\n' + helper + '\nclassify_startup_journal "$ROLE" "$JOURNAL"'],
                                        env={**os.environ, 'ROLE': role, 'JOURNAL': journal},
                                        check=True, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.stdout.strip(), expected)
                self.assertEqual(result.stderr, '')
                self.assertNotIn('PRIVATE_FIXTURE', result.stdout)
        self.assertIn('"_UID=$created_uid" "_SYSTEMD_USER_UNIT=rquickshare-$role.service"', source)
        self.assertIn('journalctl -b --quiet --no-pager -o cat -n 40', source)

    def test_given_manager_environment_when_classifying_then_no_raw_values_and_guid_supported(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        helper = 'report_env() {' + source.split('report_env() {', 1)[1].split('finish_session() {', 1)[0].rstrip()
        cases = (
            ('runtime', 'XDG_RUNTIME_DIR', '/run/user/1000', 'XDG_RUNTIME_DIR=/run/user/1000', 'match'),
            ('runtime', 'XDG_RUNTIME_DIR', '/run/user/1000', 'XDG_RUNTIME_DIR=PRIVATE_FIXTURE', 'other'),
            ('wayland', 'WAYLAND_DISPLAY', 'virtual', 'XDG_RUNTIME_DIR=PRIVATE_FIXTURE', 'missing'),
            ('runtime', 'XDG_RUNTIME_DIR', '', 'XDG_RUNTIME_DIR=', 'unavailable'),
            ('session-bus', 'DBUS_SESSION_BUS_ADDRESS', 'unix:path=/run/user/1000/bus', 'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus,guid=0123456789abcdef0123456789abcdef', 'match'),
            ('session-bus', 'DBUS_SESSION_BUS_ADDRESS', 'unix:path=/run/user/1000/bus', 'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus,guid=PRIVATE_FIXTURE', 'other'),
        )
        for label, key, expected, raw, category in cases:
            with self.subTest(label=label, category=category):
                result = subprocess.run(['bash', '-c', 'set -Eeuo pipefail\nmanager_env=$RAW\n' + helper + '\nreport_env "$LABEL" "$KEY" "$EXPECTED"'],
                                        env={**os.environ, 'LABEL': label, 'KEY': key, 'EXPECTED': expected, 'RAW': raw},
                                        check=True, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.stdout.strip(), f'manager-{label}={category}')
                self.assertEqual(result.stderr, '')
                self.assertNotIn('PRIVATE_FIXTURE', result.stdout)

    def test_given_synthetic_account_when_cleaning_up_then_wait_for_all_real_and_effective_uid_processes(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        workflow_commands = '\n'.join(step['run'] for step in workflow('native-sandbox-capability.yml')['jobs']['installed-session']['steps'])
        for text_source in (source, workflow_commands):
            helper = 'wait_owned_user_exit() {' + text_source.split('wait_owned_user_exit() {', 1)[1].split('cleanup() {', 1)[0].rstrip()
            self.assertLess(text_source.index('if ! wait_owned_user_exit'), text_source.index('userdel "$account"'))
            with tempfile.TemporaryDirectory() as scratch:
                counter = Path(scratch) / 'calls'
                for scenario, expected_status, expected_calls in (
                        ('empty', 0, '1'), ('effective-then-empty', 0, '2'),
                        ('real-then-empty', 0, '2'), ('never-exits', 1, '2'), ('ps-error', 1, '1')):
                    with self.subTest(scenario=scenario):
                        counter.write_text('0')
                        fake = r'''set -Eeuo pipefail
created_uid=4242
ps() {
    local count
    count=$(cat "$COUNTER")
    printf '%s\n' "$((count+1))" > "$COUNTER"
    [[ $SCENARIO != ps-error ]] || return 1
    printf '0 0\n'
    if [[ $SCENARIO == never-exits || ( $SCENARIO == effective-then-empty && $count == 0 ) ]]; then
        printf '4242 0\n'
    elif [[ $SCENARIO == real-then-empty && $count == 0 ]]; then
        printf '0 4242\n'
    fi
}
sleep() { if [[ $SCENARIO == never-exits ]]; then SECONDS=$((SECONDS+31)); fi; }
'''
                        result = subprocess.run(['bash', '-c', fake + helper + '\nwait_owned_user_exit'],
                                                env={**os.environ, 'COUNTER': str(counter), 'SCENARIO': scenario},
                                                capture_output=True, text=True, timeout=5)
                        self.assertEqual(result.returncode, expected_status, result.stderr)
                        self.assertEqual(counter.read_text().strip(), expected_calls)

    def test_given_kded_startup_when_waiting_for_real_control_reply_then_fail_closed(self):
        source = (ROOT / 'scripts/ci-native-installed-migration.sh').read_text()
        helper = 'watcher_modules() {' + source.split('watcher_modules() {', 1)[1].split('\nsession_phase=watcher-control', 1)[0]
        # Emulate only the external busctl boundary, not the readiness logic.
        cases = (
            ('ready', 'as 1 "statusnotifierwatcher"', 0, 1),
            ('missing-object', 'as 0', 0, 2),
            ('missing-method', 'as 0', 0, 2),
            ('permission-denied', '', 1, 1),
            ('malformed', '', 1, 1),
            ('never-ready', '', 1, 2),
        )
        with tempfile.TemporaryDirectory() as scratch:
            counter = Path(scratch) / 'calls'
            for scenario, expected, status, calls in cases:
                with self.subTest(scenario=scenario):
                    counter.write_text('0')
                    fake = r'''
set -Eeuo pipefail
busctl() {
    local count
    count=$(cat "$COUNTER")
    printf '%s\n' "$((count+1))" > "$COUNTER"
    case $SCENARIO in
        ready) printf 'as 1 "statusnotifierwatcher"\n' ;;
        missing-object|missing-method|never-ready)
            if [[ $count == 0 || $SCENARIO == never-ready ]]; then
                if [[ $SCENARIO == missing-method ]]; then printf 'Unknown method\n' >&2
                else printf 'No such object path\n' >&2; fi
                return 1
            fi
            printf 'as 0\n' ;;
        permission-denied) printf 'Access denied\n' >&2; return 1 ;;
        malformed) printf 'b true\n' ;;
    esac
}
# Advance the fake readiness clock without sleeping; the real helper owns
# the deadline and decides whether another external observation is allowed.
sleep() { SECONDS=$((SECONDS + 15)); }
'''
                    # For transient errors the next readiness observation is
                    # still allowed; persistent absence stops after the bound.
                    result = subprocess.run(['bash', '-c', fake + helper + '\nwatcher_modules 15'],
                                            env={**os.environ, 'COUNTER': str(counter), 'SCENARIO': scenario},
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, status)
                    self.assertEqual(result.stdout.strip(), expected)
                    self.assertEqual(int(counter.read_text()), calls)

    def test_external_actions_are_pinned_to_full_commit_sha(self):
        files = sorted((ROOT / '.github/workflows').glob('*.y*ml'))
        self.assertTrue(files)
        checked = 0

        for path in files:
            document = workflow(path.name)

            for job in document.get('jobs', {}).values():
                for step in [job, *job.get('steps', [])]:
                    reference = step.get('uses', '')

                    if not reference or reference.startswith('./'):
                        continue

                    checked += 1

                    with self.subTest(workflow=path.name, action=reference):
                        self.assertRegex(reference, r'@[0-9a-f]{40}$')

        self.assertGreater(checked, 0)

    def test_native_stable_gate_runs_current_helper_integration_and_rejects_missing_results(self):
        # The real shell runner is exercised; Cargo is the external boundary.
        inventory = {
            'lib': [
                'preview::tests::given_cancelled_busy_or_missing_decoder_when_requested_then_no_queued_operation_starts',
                'preview::tests::given_external_process_failures_when_cancelled_or_malformed_then_owned_children_are_reaped',
                'extra_lib_fixture',
            ],
            'bin': [
                'lifecycle::tests::given_signal_and_close_racing_when_both_complete_then_shutdown_is_idempotently_cancelled',
                'ingress::tests::given_dropped_image_wait_when_worker_is_cancelled_then_gate_remains_owned_and_shutdown_joins',
                'portal::tests::given_pending_portal_when_gui_wait_drops_or_owner_disappears_then_close_is_owned_and_ingress_shutdown_joins',
                'extra_bin_fixture',
            ],
            'integration': [
                'given_actual_sandbox_helper_when_decoding_fixture_then_exact_rgba_is_verified',
            ],
        }
        for scenario in ('complete', 'missing-inventory', 'incomplete-result'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                cargo = root / 'cargo'
                trace = root / 'trace.jsonl'
                cargo.write_text(
                    '#!/usr/bin/env python3\n'
                    'import json,os,sys\n'
                    'args=sys.argv[1:]\n'
                    'assert args[:5]==["+stable","test","--locked","--manifest-path","native_desktop/Cargo.toml"]\n'
                    'rest=args[5:]\n'
                    'inventory="--list" in rest\n'
                    'if inventory: rest=rest[:-2]\n'
                    'targets={("--lib",):"lib",("--bin","rquickshare"):"bin",'
                    '("--test","preview_helper"):"integration",("--doc",):"doc"}\n'
                    'target=targets[tuple(rest)]\n'
                    'with open(os.environ["CARGO_TRACE"],"a") as out:\n'
                    '    out.write(json.dumps([target,"list" if inventory else "run"])+"\\n")\n'
                    'names=json.loads(os.environ["CARGO_INVENTORY"]).get(target,[])\n'
                    'scenario=os.environ["CARGO_SCENARIO"]\n'
                    'if inventory:\n'
                    '    if target=="integration" and scenario=="missing-inventory": names=[]\n'
                    '    for name in names: print(name+": test")\n'
                    'else:\n'
                    '    count=len(names)\n'
                    '    if target=="integration" and scenario=="incomplete-result": count=0\n'
                    '    print(f"test result: ok. {count} passed; 0 failed; 0 ignored;")\n')
                cargo.chmod(0o755)
                env = {
                    **os.environ,
                    'PATH': str(root) + os.pathsep + os.environ['PATH'],
                    'CARGO_TRACE': str(trace),
                    'CARGO_INVENTORY': json.dumps(inventory),
                    'CARGO_SCENARIO': scenario,
                }
                result = subprocess.run(
                    ['bash', str(ROOT / 'scripts/ci-native-gtk-test-groups.sh'), 'stable'],
                    env=env, capture_output=True, text=True, timeout=10)
                calls = [json.loads(line) for line in trace.read_text().splitlines()]
                expected = [
                    ['lib', 'list'], ['lib', 'run'],
                    ['bin', 'list'], ['bin', 'run'],
                    ['integration', 'list'],
                ]
                if scenario != 'missing-inventory':
                    expected.append(['integration', 'run'])
                if scenario == 'complete':
                    expected.append(['doc', 'run'])
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Native GTK integration', result.stderr)
                self.assertEqual(calls, expected)

    def pnpm_bootstraps(self):
        for filename in ('build.yml', 'feature-package-smoke.yml', 'lint.yml', 'release.yml'):
            matches = []
            for job in workflow(filename)['jobs'].values():
                for step in job.get('steps', []):
                    if step.get('name') == 'Enable pnpm':
                        matches.append(step)
                        nodes = [candidate for candidate in job['steps']
                                 if candidate.get('uses', '').startswith('actions/setup-node@')]
                        self.assertEqual(len(nodes), 1, filename)
                        self.assertEqual(nodes[0]['with']['node-version'], '26.13.0')
            self.assertEqual(len(matches), 1, filename)
            self.assertEqual(matches[0]['shell'], 'bash')
            yield filename, matches[0]['run']

    def run_pnpm_bootstrap(self, script, root, *, exit_code=0, missing_temp=False,
                           broken_path=False):
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        npm = bin_dir / 'npm'
        npm.write_text(
            '#!/usr/bin/env python3\n'
            'import json,os,pathlib,sys\n'
            'args=sys.argv[1:]\n'
            'pathlib.Path(os.environ["NPM_TRACE"]).write_text(json.dumps(args))\n'
            'if int(os.environ["NPM_EXIT"]):sys.exit(int(os.environ["NPM_EXIT"]))\n'
            'prefix=pathlib.Path(args[args.index("--prefix")+1])\n'
            'if str(prefix)!=os.environ["EXPECTED_PREFIX"]:sys.exit(92)\n'
            'shim=prefix/"node_modules"/".bin"/"pnpm"\n'
            'shim.parent.mkdir(parents=True,exist_ok=True)\n'
            'shim.write_text("#!/bin/sh\\nprintf \'9.7.0\\\\n\'\\n")\n'
            'shim.chmod(0o755)\n')
        npm.chmod(0o755)
        trace = root / 'trace.json'
        github_path = root / ('missing-parent/path' if broken_path else 'github-path')
        env = {**os.environ, 'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
               'RUNNER_TEMP': str(root), 'GITHUB_PATH': str(github_path),
               'NPM_TRACE': str(trace), 'NPM_EXIT': str(exit_code),
               'EXPECTED_PREFIX': str(root / 'rquickshare-pnpm')}
        if missing_temp:
            env.pop('RUNNER_TEMP')
        result = subprocess.run(['bash', '-c', script], env=env, cwd=root,
                                capture_output=True, text=True, timeout=10)
        return result, trace, github_path

    def test_GivenNode26AndPinnedPnpm_WhenBootstrapRuns_ThenJobLocalShimIsUsable(self):
        for filename, script in self.pnpm_bootstraps():
            for suffix in ('plain', 'space and Unicode-π'):
                with self.subTest(workflow=filename, path=suffix), tempfile.TemporaryDirectory() as temp:
                    # Arrange: npm is the external boundary; the workflow shell is real.
                    root = Path(temp) / suffix
                    root.mkdir()
                    # Act: execute the checked-in workflow bootstrap.
                    result, trace, github_path = self.run_pnpm_bootstrap(script, root)
                    # Assert: exact installation contract and exported executable.
                    self.assertEqual(result.returncode, 0, result.stderr)
                    prefix = root / 'rquickshare-pnpm'
                    self.assertEqual(json.loads(trace.read_text()), [
                        'install', '--prefix', str(prefix), '--no-save', '--ignore-scripts',
                        '--no-audit', '--no-fund', 'pnpm@9.7.0'])
                    self.assertEqual(github_path.read_text(), str(prefix / 'node_modules/.bin') + '\n')
                    env = {**os.environ, 'PATH': github_path.read_text().strip() + os.pathsep + os.environ['PATH']}
                    version = subprocess.run(['pnpm', '--version'], env=env, capture_output=True,
                                             text=True, timeout=10)
                    self.assertEqual(version.returncode, 0, version.stderr)
                    self.assertEqual(version.stdout, '9.7.0\n')

    def test_GivenNpmFailure_WhenBootstrapRuns_ThenExactFailureStopsPathExport(self):
        for filename, script in self.pnpm_bootstraps():
            for code in (1, 23):
                with self.subTest(workflow=filename, code=code), tempfile.TemporaryDirectory() as temp:
                    # Arrange / Act: inject only the external npm failure.
                    result, trace, github_path = self.run_pnpm_bootstrap(script, Path(temp), exit_code=code)
                    # Assert: no fallback/global install or successful PATH receipt.
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertTrue(trace.is_file())
                    self.assertFalse(github_path.exists())

    def test_GivenMissingRunnerTemp_WhenBootstrapRuns_ThenNoInstallIsAttempted(self):
        for filename, script in self.pnpm_bootstraps():
            with self.subTest(workflow=filename), tempfile.TemporaryDirectory() as temp:
                # Arrange / Act: omit the job-owned installation boundary.
                result, trace, github_path = self.run_pnpm_bootstrap(script, Path(temp), missing_temp=True)
                # Assert: fail before npm or a path export can touch another location.
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(trace.exists())
                self.assertFalse(github_path.exists())

    def test_GivenPathExportFailure_WhenBootstrapRuns_ThenJobCannotReportSuccess(self):
        for filename, script in self.pnpm_bootstraps():
            with self.subTest(workflow=filename), tempfile.TemporaryDirectory() as temp:
                # Arrange / Act: make the runner's PATH receipt unwritable by construction.
                result, trace, github_path = self.run_pnpm_bootstrap(script, Path(temp), broken_path=True)
                # Assert: installation success alone is insufficient.
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(trace.is_file())
                self.assertFalse(github_path.exists())

    def test_GivenOrdinaryCI_WhenParsed_ThenJobsRemainIndependentAndBounded(self):
        expected = [
            (self.preflight, dict(scope=5, rust_format=10, frontend=10,
                                  core_tests=20,
                                  clippy='${{ matrix.timeout_minutes }}', admission=5)),
            (self.gtk, dict(scope=5, native_gtk=30, admission=5)),
        ]
        for doc, budgets in expected:
            with self.subTest(workflow=doc['name']):
                self.assertEqual(set(doc['jobs']), set(budgets))
                self.assertEqual(doc['permissions'], {'contents': 'read'})
                self.assertEqual(set(doc['on']), {'push', 'pull_request', 'workflow_dispatch'})
                for name, minutes in budgets.items():
                    job = doc['jobs'][name]
                    self.assertEqual(job['timeout-minutes'], str(minutes))
                    self.assertNotIn('environment', job)
                    self.assertNotIn('continue-on-error', job)
                    if name not in ('scope', 'admission'):
                        self.assertEqual(job['needs'], 'scope')
                for job in doc['jobs'].values():
                    for step in job.get('steps', []):
                        self.assertNotIn('continue-on-error', step)
                        if step.get('uses', '').startswith('actions/checkout@'):
                            self.assertEqual(step['with']['persist-credentials'], 'false')
                self.assertNotIn('${{ secrets.', str(doc))
                self.assertEqual(doc['jobs']['admission']['if'], 'always()')
                self.assertEqual(doc['concurrency']['cancel-in-progress'], 'true')
        clippy = self.preflight['jobs']['clippy']
        self.assertEqual(clippy['runs-on'], '${{ matrix.os }}')
        self.assertEqual(clippy['strategy']['matrix'], {'include': [
            {'directory': 'core_lib', 'clippy_args': '--all-features --all-targets',
             'os': 'ubuntu-latest', 'timeout_minutes': '20'},
            {'directory': 'app/main/src-tauri', 'clippy_args': '--no-default-features --all-targets',
             'os': 'ubuntu-24.04', 'timeout_minutes': '35'},
        ]})
        self.assertEqual(self.preflight['jobs']['admission']['needs'],
                         ['scope', 'rust_format', 'frontend', 'core_tests', 'clippy'])
        self.assertEqual(self.gtk['jobs']['admission']['needs'], ['scope', 'native_gtk'])
        self.assertEqual(self.preflight['jobs']['admission']['name'], 'Preflight admission')
        self.assertEqual(self.gtk['jobs']['admission']['name'], 'Native GTK admission')
        self.assertEqual(self.preflight['jobs']['admission']['env'], dict(
            SCOPE_RESULT='${{ needs.scope.result }}',
            PREFLIGHT_REQUIRED='${{ needs.scope.outputs.preflight }}',
            RUST_RESULT='${{ needs.rust_format.result }}',
            FRONTEND_RESULT='${{ needs.frontend.result }}',
            CORE_RESULT='${{ needs.core_tests.result }}',
            CLIPPY_RESULT='${{ needs.clippy.result }}'))
        self.assertEqual(self.gtk['jobs']['admission']['env'], dict(
            SCOPE_RESULT='${{ needs.scope.result }}',
            GTK_REQUIRED='${{ needs.scope.outputs.gtk }}',
            GTK_RESULT='${{ needs.native_gtk.result }}'))

    def test_GivenRustCaches_WhenRestored_ThenOnlyTrustedDevCanSaveAndConfigurationsStaySeparate(self):
        caches = []
        for doc in (self.preflight, self.gtk):
            for job in doc['jobs'].values():
                caches.extend(step['with'] for step in job.get('steps', [])
                              if step.get('uses') == 'Swatinem/rust-cache@d1527c8f67ef9af357290475d4af4b0fab8f12e0')
        self.assertEqual(len(caches), 3)
        self.assertEqual(len({cache['shared-key'] for cache in caches}), 3)
        for cache in caches:
            self.assertEqual(cache['save-if'], TRUSTED_CACHE_WRITER)
            self.assertIn('-> target', cache['workspaces'])

    def test_GivenOrdinaryCommands_WhenInspected_ThenLockedTestsRunOnceWithoutStressOrCoverage(self):
        for doc in (self.preflight, self.gtk):
            commands = '\n'.join(step.get('run', '') for job in doc['jobs'].values()
                                 for step in job.get('steps', []))
            self.assertNotIn('test-groups.sh stress', commands)
            self.assertNotIn('llvm-cov', commands)
            self.assertNotIn('--coverage', commands)
            selector = 'ci-core-test-groups.sh stable' if doc is self.preflight else 'ci-native-gtk-test-groups.sh stable'
            self.assertEqual(commands.count(selector), 1)
        contracts = '\n'.join(step.get('run', '') for step in
                              self.preflight['jobs']['rust_format']['steps'])
        self.assertIn('-m pip install -r scripts/requirements-ci.txt', contracts)
        self.assertEqual(contracts.count('-m unittest discover -s scripts/tests'), 1)
        core = (ROOT / 'scripts/ci-core-test-groups.sh').read_text()
        commands = [line for line in core.splitlines() if '$(cargo test ' in line]
        self.assertEqual(len(commands), 3)
        for command in commands:
            self.assertIn('cargo test --locked ', command)
        self.assertNotIn('--skip ', core)
        clippy_steps = self.preflight['jobs']['clippy']['steps']
        clippy = next(step['run'] for step in clippy_steps if step.get('name') == 'Clippy')
        desktop = next(step['run'] for step in clippy_steps if step.get('name') == 'Desktop Rust unit tests')
        self.assertIn('clippy --locked ', clippy)
        self.assertIn('test --locked ', desktop)

    def test_GivenManualSyntaxCheck_WhenInputsAreResolved_ThenAllWorkflowFilesExist(self):
        checker = workflow('native-release-check.yml')
        self.assertEqual(set(checker['on']), {'workflow_dispatch'})
        self.assertEqual(checker['jobs']['workflow-syntax']['timeout-minutes'], '10')
        command = checker['jobs']['workflow-syntax']['steps'][-1]['run']
        paths = re.findall(r'\.github/workflows/[\w.-]+\.yml', command)
        self.assertEqual(set(paths), {'.github/workflows/' + name for name in (
            'lint.yml', 'native-gtk-ui.yml', 'native-tag-publish.yml', 'native-apt-refresh.yml')})
        for path in paths:
            self.assertTrue((ROOT / path).is_file(), path)

    def run_gate(self, doc, values):
        gate = doc['jobs']['admission']
        self.assertEqual(len(gate['steps']), 1)
        return subprocess.run(['bash', '-c', gate['steps'][0]['run']],
                              env={**os.environ, **values}, capture_output=True,
                              text=True, timeout=10).returncode

    def test_GivenPreflightDependencies_WhenAdmissionRuns_ThenOnlyExactApplicableOutcomesPass(self):
        dependencies = ('RUST_RESULT', 'FRONTEND_RESULT', 'CORE_RESULT', 'CLIPPY_RESULT')
        for required, expected in (('true', 'success'), ('false', 'skipped')):
            values = dict(SCOPE_RESULT='success', PREFLIGHT_REQUIRED=required,
                          **dict.fromkeys(dependencies, expected))
            with self.subTest(required=required, case='all exact outcomes'):
                self.assertEqual(self.run_gate(self.preflight, values), 0)
            for dependency in dependencies:
                for result in ('success', 'failure', 'cancelled', 'skipped', ''):
                    if result == expected:
                        continue
                    with self.subTest(required=required, dependency=dependency, result=result):
                        self.assertNotEqual(self.run_gate(self.preflight,
                            {**values, dependency: result}), 0)

    def test_GivenGTKDependency_WhenAdmissionRuns_ThenOnlyExactApplicableOutcomesPass(self):
        for required, expected in (('true', 'success'), ('false', 'skipped')):
            for result in ('success', 'failure', 'cancelled', 'skipped', ''):
                with self.subTest(required=required, result=result):
                    code = self.run_gate(self.gtk, dict(SCOPE_RESULT='success',
                                         GTK_REQUIRED=required, GTK_RESULT=result))
                    self.assertEqual(code == 0, result == expected)

    def test_GivenInvalidScope_WhenEitherGateRuns_ThenNoDependencySuccessCanAuthorizeIt(self):
        for doc, output, dependencies in (
            (self.preflight, 'PREFLIGHT_REQUIRED', ['RUST_RESULT', 'FRONTEND_RESULT', 'CORE_RESULT', 'CLIPPY_RESULT']),
            (self.gtk, 'GTK_REQUIRED', ['GTK_RESULT']),
        ):
            self.assertEqual(doc['jobs']['admission']['env']['SCOPE_RESULT'], '${{ needs.scope.result }}')
            self.assertEqual(doc['jobs']['admission']['env'][output],
                             '${{ needs.scope.outputs.' + ('preflight' if output == 'PREFLIGHT_REQUIRED' else 'gtk') + ' }}')
            for scope_result, scope_output in (
                ('failure', 'true'), ('cancelled', 'true'), ('skipped', 'false'),
                ('', 'true'), ('success', ''), ('success', 'unknown'),
            ):
                with self.subTest(workflow=doc['name'], result=scope_result, output=scope_output):
                    values = dict.fromkeys(dependencies, 'success')
                    values.update(SCOPE_RESULT=scope_result, **{output: scope_output})
                    self.assertNotEqual(self.run_gate(doc, values), 0)


if __name__ == '__main__':
    unittest.main()
