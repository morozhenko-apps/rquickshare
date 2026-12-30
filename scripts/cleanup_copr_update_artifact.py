"""Remove only the run-owned public SRPM handoff after native acceptance."""
import argparse
import os
import re
import subprocess

from native_copr import REPO, read_api, require

NAME = "copr-update-prepared-not-submitted"
ID = re.compile(r"[1-9][0-9]{0,15}\Z")


def artifacts(run, *, api=read_api):
    require(isinstance(run, str) and ID.fullmatch(run), "artifact-run-id")
    endpoint = f"repos/{REPO}/actions/runs/{run}/artifacts?name={NAME}&per_page=100"
    result = api(endpoint)
    rows = result.get("artifacts")
    require(isinstance(rows, list) and type(result.get("total_count")) is int and
            result["total_count"] == len(rows) <= 1, "artifact-inventory")
    for row in rows:
        require(isinstance(row, dict) and row.get("name") == NAME and
                type(row.get("id")) is int and ID.fullmatch(str(row["id"])) and
                isinstance(row.get("workflow_run"), dict) and row["workflow_run"].get("id") == int(run),
                "artifact-identity")
    return rows


def delete(artifact):
    result = subprocess.run(["gh", "api", "--method", "DELETE", f"repos/{REPO}/actions/artifacts/{artifact}"],
                            capture_output=True, timeout=30, check=False)
    # The authenticated listing after deletion establishes its actual outcome.
    return result.returncode == 0


def cleanup(run, expected=None, *, api=read_api, remove=delete):
    require(expected is None or isinstance(expected, str) and ID.fullmatch(expected), "artifact-id")
    rows = artifacts(run, api=api)
    if not rows:
        return
    artifact = str(rows[0]["id"])
    require(expected is None or expected == artifact, "artifact-identity")
    try:
        remove(artifact)
    except (OSError, subprocess.SubprocessError):
        pass
    require(not artifacts(run, api=api), "artifact-cleanup-unverified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery-id", required=True)
    parser.add_argument("--expected-artifact-id")
    args = parser.parse_args()
    try:
        require(os.environ.get("GITHUB_REPOSITORY", "").lower() == REPO and
                os.environ.get("GITHUB_REF") == "refs/heads/master" and
                os.environ.get("GITHUB_WORKFLOW_REF") == REPO + "/.github/workflows/copr-release.yml@refs/heads/master",
                "artifact-workflow")
        cleanup(args.delivery_id, args.expected_artifact_id)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        parser.exit(1, "COPR temporary artifact cleanup unverified; native acceptance is separate\n")
    print("COPR verified update handoff absent")


if __name__ == "__main__":
    main()
