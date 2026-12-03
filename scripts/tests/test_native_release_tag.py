import os
import subprocess
import sys
from pathlib import Path
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).parents[1]))
import native_release_tag as release_tag


class NativeReleaseTagTests(unittest.TestCase):
    def test_given_native_1_0_0_publication_when_noted_then_accepted_limitations_are_disclosed(self):
        workflow = (Path(__file__).parents[2] / ".github/workflows/native-tag-publish.yml").read_text()
        self.assertIn('if [[ "$TAG" == "native/v1.0.0" || "$TAG" == "native/v1.0.1" ]]', workflow)
        self.assertIn("issues/8", workflow)
        self.assertIn("issues/16", workflow)
        self.assertIn("Neither issue is claimed fixed", workflow)
        self.assertIn("explicit consent", workflow)

    def test_given_admitted_release_when_notes_are_generated_then_downloads_are_actionable(self):
        workflow_path = Path(__file__).parents[2] / ".github/workflows/native-tag-publish.yml"
        jobs = yaml.load(workflow_path.read_text(), Loader=yaml.BaseLoader)["jobs"]
        job = jobs["github-release"]
        self.assertIn("publish", job["needs"])
        step, = [step for step in job["steps"] if "gh release create" in step.get("run", "")]
        self.assertEqual(step["env"]["VERSION"], "${{ needs.admission.outputs.version }}")
        self.assertEqual(step["env"]["REVISION"], "${{ needs.admission.outputs.revision }}")
        # Run the real release shell; only the external GitHub CLI is replaced.
        for version, revision in (("0.9.0", "4"), ("1.0.0", "1"), ("1.0.1", "1"), ("2.4.6", "12")):
            with self.subTest(version=version, revision=revision):
                tag = "native/v" + version
                env = {**os.environ, "TAG": tag, "VERSION": version,
                       "REVISION": revision, "GITHUB_REPOSITORY": "example/rquickshare"}
                script = "gh() { printf '%s\\0' \"$@\"; }\n" + step["run"]
                proc = subprocess.run(["bash", "-c", script], env=env,
                                      capture_output=True, text=True, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                args = proc.stdout.rstrip("\0").split("\0")
                self.assertEqual(args[:8], ["release", "create", tag, "--repo",
                                            "example/rquickshare", "--verify-tag",
                                            "--title", "rQuickShare " + version])
                self.assertEqual(args[8], "--notes")
                self.assertEqual(len(args), 10)
                notes = args[9]
                base = "https://download.morozhenko.com/dist/rQuickShare/linux/"
                package = f"rquickshare-native_{version}-{revision}_amd64.deb"
                self.assertIn(base + package + " ", notes)
                self.assertNotIn(base + " ", notes)
                self.assertIn("https://morozhenko.com/rquickshare/install/linux ", notes)
                self.assertIn("Ubuntu 26.04 amd64", notes)
                self.assertIn("No Arch Linux package is provided", notes)
                self.assertIn("Windows and macOS are not shipped", notes)
                self.assertIn("No GitHub binary attachments", notes)
                self.assertEqual("issues/8" in notes, version in ("0.9.0", "1.0.0", "1.0.1"))
                self.assertEqual("issues/16" in notes, version in ("1.0.0", "1.0.1"))
                if version in ("1.0.0", "1.0.1"):
                    self.assertIn("Neither issue is claimed fixed", notes)
                    self.assertIn("explicit consent", notes)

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
