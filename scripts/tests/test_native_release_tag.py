import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).parents[1]))
import native_release_tag as release_tag
import native_release_metadata as metadata


class NativeReleaseTagTests(unittest.TestCase):
    def test_given_native_1_0_0_publication_when_noted_then_accepted_limitations_are_disclosed(self):
        for version in ("1.0.0", "1.0.1"):
            with self.subTest(version=version):
                notes = metadata.body(version, "1", "Maintenance release.")
                self.assertIn("issues/8", notes)
                self.assertIn("issues/16", notes)
                self.assertIn("Neither issue is claimed fixed", notes)
                self.assertIn("explicit consent", notes)

    def test_given_admitted_release_when_notes_are_generated_then_downloads_are_actionable(self):
        workflow_path = Path(__file__).parents[2] / ".github/workflows/native-tag-publish.yml"
        jobs = yaml.load(workflow_path.read_text(), Loader=yaml.BaseLoader)["jobs"]
        job = jobs["github-release"]
        self.assertIn("publish", job["needs"])
        step, = [step for step in job["steps"] if "native_release_metadata.py" in step.get("run", "")]
        self.assertEqual(step["env"]["VERSION"], "${{ needs.admission.outputs.version }}")
        self.assertEqual(step["env"]["REVISION"], "${{ needs.admission.outputs.revision }}")
        self.assertIn('--repository "$GITHUB_REPOSITORY" --version "$VERSION" --revision "$REVISION"', step["run"])
        script = Path(__file__).parents[1] / "native_release_metadata.py"
        # Run the real CLI and notes-file admission; replace only external GitHub.
        for version, revision in (("0.9.0", "4"), ("1.0.0", "1"), ("1.0.1", "1"), ("2.4.6", "12")):
            with self.subTest(version=version, revision=revision), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                state = root / "state.json"
                calls = root / "calls.json"
                notes_path = root / "notes.json"
                notes_path.write_text(json.dumps({"version": version, "notes": "Maintenance release."}))
                fake = root / "gh"
                fake.write_text(
                    "#!" + sys.executable + "\n"
                    "import json, os, sys\n"
                    "from pathlib import Path\n"
                    "args = sys.argv[1:]\n"
                    "state = Path(os.environ['FAKE_GH_STATE'])\n"
                    "if args[0] == 'api':\n"
                    "    print(state.read_text() if state.exists() else '[]')\n"
                    "elif args[:2] == ['release', 'create']:\n"
                    "    Path(os.environ['FAKE_GH_CALLS']).write_text(json.dumps(args))\n"
                    "    body = Path(args[args.index('--notes-file') + 1]).read_text()\n"
                    "    state.write_text(json.dumps([{'tag_name': args[2], 'name': args[args.index('--title') + 1], "
                    "'body': body, 'draft': False, 'prerelease': False, 'assets': [], 'published_at': 'fixture'}]))\n"
                    "else:\n"
                    "    sys.exit(2)\n"
                )
                fake.chmod(0o700)
                env = {**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"],
                       "FAKE_GH_STATE": str(state), "FAKE_GH_CALLS": str(calls)}
                proc = subprocess.run([sys.executable, str(script), "--repository", "example/rquickshare",
                                       "--version", version, "--revision", revision, "--notes", str(notes_path)],
                                      env=env, capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                args = json.loads(calls.read_text())
                self.assertEqual(args[:8], ["release", "create", "native/v" + version, "--repo",
                                            "example/rquickshare", "--verify-tag",
                                            "--title", "rQuickShare Native " + version])
                self.assertEqual(args[8], "--notes-file")
                self.assertEqual(len(args), 10)
                notes = json.loads(state.read_text())[0]["body"]
                base = "https://download.morozhenko.com/dist/rQuickShare/linux/"
                package = f"rquickshare-native_{version}-{revision}_amd64.deb"
                self.assertIn(base + package + "\n", notes)
                self.assertNotIn(base + "\n", notes)
                self.assertIn("https://morozhenko.com/rquickshare/install/linux\n", notes)
                self.assertIn("Maintenance release.", notes)
                self.assertIn("Ubuntu 26.04 amd64", notes)
                self.assertIn("No Arch Linux package is provided", notes)
                self.assertIn("Windows and macOS are not shipped", notes)
                self.assertIn("No GitHub binary attachments", notes)
                self.assertEqual("issues/8" in notes, version in ("0.9.0", "1.0.0", "1.0.1"))
                self.assertEqual("issues/16" in notes, version in ("1.0.0", "1.0.1"))
                if version in ("1.0.0", "1.0.1"):
                    self.assertIn("Neither issue is claimed fixed", notes)
                    self.assertIn("explicit consent", notes)
                # Reconciliation must not create another release.
                calls.unlink()
                retry = subprocess.run(proc.args, env=env, capture_output=True, text=True, timeout=15)
                self.assertEqual(retry.returncode, 0, retry.stderr)
                self.assertFalse(calls.exists())

    def test_given_independent_product_semver_when_tagged_then_only_native_namespace_is_used(self):
        for version in ("0.0.0", "0.9.0", "1.0.0", "12.34.56", "123456.0.9876"):
            with self.subTest(version=version):
                tag = release_tag.tag_from_version(version)
                self.assertEqual(tag, "native/v" + version)
                self.assertEqual(release_tag.version_from_tag(tag), version)

    def test_given_upstream_or_untrusted_ref_when_parsed_then_it_cannot_be_a_native_release(self):
        invalid = (
            "", "v0.9.0", "v0.11.5", "native/v", "native/v1", "native/v1.2",
            "native/v1.2.3.4", "native/v01.2.3", "native/v1.02.3",
            "native/v1.2.03", "native/v1.2.3-rc1", "native/v1.2.3+build",
            "native/v-1.2.3", "native/v1.2.-3", "native/v1.2.3/",
            "native/v1.2.3/extra", "native/v1.2.3\\other",
            "native/../v1.2.3", "native/v1.2.3\n", "native/v1.2.3 ",
            "Native/v1.2.3", "native/V1.2.3", "native/v1.２.3",
            "native/v1.2.3\\n", "refs/tags/native/v1.2.3",
        )
        for value in invalid:
            with self.subTest(ref=value), self.assertRaises(ValueError):
                release_tag.version_from_tag(value)
        for value in invalid + ("1.2.3.4", "01.2.3", "1.2.3+test"):
            with self.subTest(version=value), self.assertRaises(ValueError):
                release_tag.tag_from_version(value)

    def test_given_native_source_tag_cli_when_admitted_then_exact_version_is_returned(self):
        script = Path(__file__).parents[1] / "native_release_tag.py"
        for operation, value, output in (
            ("version", "native/v0.9.0", "0.9.0"),
            ("tag", "0.9.0", "native/v0.9.0"),
            ("version", "native/v1.0.0", "1.0.0"),
        ):
            with self.subTest(operation=operation, value=value):
                proc = subprocess.run([sys.executable, str(script), operation, value], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout, output + "\n")
        for operation, value in (("version", "v0.9.0"), ("version", "native/v0.9.0-rc1"), ("tag", "0.9.0-rc1")):
            with self.subTest(operation=operation, value=value):
                proc = subprocess.run([sys.executable, str(script), operation, value], capture_output=True, text=True)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")


if __name__ == "__main__":
    unittest.main()
