#!/usr/bin/env node
// Release-only finalizer. The R2 publisher emits the receipt ONLY after
// public GET readback verifies the exact bytes. Candidates never invoke it.
import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import path from "node:path";

const REPO = "morozhenko-apps/rquickshare";
const BASE = "https://download.morozhenko.com/dist/rQuickShare/";
const NAMES = new Set(["native-package", "native-fedora-package"]);
const isSha = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);

export function validateR2Receipt(receipt) {
  if (!receipt || receipt.schema !== 1 || receipt.product !== "rQuickShare" ||
      receipt.base_url !== BASE ||
      !/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(receipt.version ?? "") ||
      !/^[0-9a-f]{40}$/.test(receipt.commit ?? "") ||
      !Number.isSafeInteger(receipt.revision) || receipt.revision < 1 || receipt.revision > 2147483647 ||
      !Array.isArray(receipt.artifacts) || ![1, 2].includes(receipt.artifacts.length) ||
      new Set(receipt.artifacts.map(item => item.name)).size !== receipt.artifacts.length ||
      !receipt.artifacts.some(item => item.name === "native-package") ||
      receipt.artifacts.some(item => !NAMES.has(item.name))) {
    throw Error("Invalid rQuickShare publication receipt or artifact scope");
  }
  // The mutable latest pointer is the final publication commit point.
  // Without verified GET body/size/checksum, no temporary source archives
  // can be deleted, even if platform binaries were already uploaded.
  const latest=receipt.latest;
  if (!latest || latest.url !== BASE + "latest.json" ||
      !isSha(latest.sha256) || latest.readback_sha256 !== latest.sha256 ||
      !Number.isSafeInteger(latest.size) || latest.size < 1 ||
      latest.readback_size !== latest.size || latest.readback_status !== 200) {
    throw Error("Missing verified final latest.json publication readback");
  }
  // r2_release.py emits one GitHub release run for the package handoff
  // archives; a receipt cannot splice archives from unrelated workflows.
  if (new Set(receipt.artifacts.map(item => item.run_id)).size !== 1) {
    throw Error("rQuickShare receipt archives must share the same source run");
  }
  // Only the exact artifacts emitted by r2_release.py can authorize
  // destruction of their temporary GitHub handoff archives. The public
  // R2 URL prefix alone does not prove the full platform payload exists.
  const version = receipt.version;
  const approved = {
    "native-package": [
      "linux/rquickshare-native_" + version + "-" + receipt.revision + "_amd64.deb",
      "linux/rquickshare-native_" + version + "-" + receipt.revision + "_amd64.deb.sha256"
    ],
    "native-fedora-package": [
      "linux/rquickshare-native-" + version + "-" + receipt.revision + ".fc45.x86_64.rpm",
      "linux/rquickshare-native-" + version + "-" + receipt.revision + ".fc45.x86_64.rpm.sha256",
      "linux/rquickshare-native-" + version + "-" + receipt.revision + ".fc45.src.rpm",
      "linux/rquickshare-native-" + version + "-" + receipt.revision + ".fc45.src.rpm.sha256"
    ]
  };
  for (const item of receipt.artifacts) {
    if (!Number.isSafeInteger(item.run_id) || item.run_id < 1 ||
        !Array.isArray(item.files) || item.files.length < 1) {
      throw Error("Missing verified R2 release files or source run");
    }
    const expectedUrls = approved[item.name].map(relative => BASE + relative);
    const actualUrls = item.files.map(file => file?.url);
    if (actualUrls.length !== expectedUrls.length ||
        new Set(actualUrls).size !== expectedUrls.length ||
        expectedUrls.some(url => !actualUrls.includes(url))) {
      throw Error("Incomplete or mismatched rQuickShare R2 platform receipt");
    }
    for (const file of item.files) {
      if (typeof file.url !== "string" ||
          !file.url.startsWith(BASE + "linux/") ||
          !isSha(file.sha256) || file.readback_sha256 !== file.sha256 ||
          !Number.isSafeInteger(file.size) || file.size < 1 ||
          file.readback_size !== file.size || file.readback_status !== 200) {
        throw Error("Missing verified public R2 readback for a release file");
      }
    }
  }
  return receipt;
}

async function listRunArtifacts(run, token, request) {
  const result = [];
  for (let page = 1; page <= 10; page++) {
    const url = "https://api.github.com/repos/" + REPO +
      "/actions/runs/" + run + "/artifacts?per_page=100&page=" + page;
    const response = await request(url, {
      headers: {Authorization: "Bearer " + token, Accept:"application/vnd.github+json"}
    });
    if (response.status !== 200) throw Error("Could not list GitHub Actions artifacts");
    const payload = await response.json();
    if (!Array.isArray(payload.artifacts) || payload.artifacts.length > 100)
      throw Error("Malformed GitHub artifact listing");
    result.push(...payload.artifacts);
    if (payload.artifacts.length < 100) return result;
  }
  throw Error("Too many artifacts for safe cleanup");
}

export async function deletePublishedArtifacts(receipt, expected, token, request = fetch) {
  validateR2Receipt(receipt);
  if (!token) throw Error("Missing Actions-write cleanup token");
  const runId = receipt.artifacts[0].run_id;
  const names = [...receipt.artifacts.map(item => item.name), "native-release-manifest", "native-signed-apt"];
  if (!expected || expected.metadata !== "accepted" || expected.run !== runId ||
      expected.commit !== receipt.commit || expected.version !== receipt.version ||
      expected.revision !== receipt.revision ||
      !expected.ids || Object.keys(expected.ids).length !== names.length ||
      names.some(name => !Number.isSafeInteger(expected.ids[name]) || expected.ids[name] < 1) ||
      new Set(Object.values(expected.ids)).size !== names.length) {
    throw Error("Missing exact cleanup authority");
  }

  const selectApproved = artifacts => {
    const approved = [];
    for (const name of names) {
      const id = expected.ids[name];
      const matches = artifacts.filter(a => a.name === name || a.id === id);
      if (matches.length > 1) throw Error("Ambiguous release artifact; refusing deletion");
      if (!matches.length) continue;
      const artifact = matches[0];
      if (artifact.id !== id || artifact.name !== name ||
          artifact.workflow_run?.id !== runId || artifact.workflow_run?.head_sha !== receipt.commit) {
        throw Error("Artifact belongs to a different build; refusing deletion");
      }
      approved.push({name, id});
    }
    return approved;
  };

  const approved = selectApproved(await listRunArtifacts(runId, token, request));
  let removed = 0;
  const confirmed = new Set();
  const headers = {Authorization:"Bearer " + token,Accept:"application/vnd.github+json"};
  const artifactUrl = id => "https://api.github.com/repos/" + REPO + "/actions/artifacts/" + id;
  // A partial listing cannot establish absence: independently prove all
  // omitted frozen IDs absent before making any destructive requests.
  const listedIds = new Set(approved.map(({id}) => id));
  for (const name of names) {
    const id = expected.ids[name];
    if (listedIds.has(id)) continue;
    const readback = await request(artifactUrl(id), {method:"GET", headers, redirect:"error"});
    if (readback.status !== 404)
      throw Error("Exact artifact missing from listing without confirmed absence");
    confirmed.add(id);
  }
  for (const {id} of approved) {
    const url = artifactUrl(id);
    const response = await request(url, {method:"DELETE", headers, redirect:"error"});
    if (response.status !== 204 && response.status !== 404)
      throw Error("GitHub Actions artifact cleanup failed");
    // Run listings can lag a successful DELETE. Require authoritative
    // absence of the exact admitted ID before accepting a stale row.
    const readback = await request(url, {method:"GET", headers, redirect:"error"});
    if (readback.status !== 404)
      throw Error("Exact artifact absence not confirmed after deletion");
    confirmed.add(id);
    if (response.status === 204) removed++;
  }
  const remaining = selectApproved(await listRunArtifacts(runId, token, request));
  if (remaining.some(({id}) => !confirmed.has(id)))
    throw Error("Unconfirmed release artifact remains in GitHub Actions listing");
  return removed;
}

async function main() {
  if (process.argv.length !== 4 || process.argv[2] !== "--verified-receipt") {
    throw Error("Usage: node scripts/cleanup-published-artifacts.mjs --verified-receipt PATH");
  }
  const receipt = JSON.parse(readFileSync(process.argv[3], "utf8"));
  const expected = {
    run: Number(process.env.GITHUB_RUN_ID), commit: process.env.GITHUB_SHA,
    version: process.env.VERSION, revision: Number(process.env.REVISION),
    metadata: process.env.METADATA_ACCEPTANCE,
    ids: {"native-package": Number(process.env.PACKAGE_ID), "native-fedora-package": Number(process.env.FEDORA_ID),
      "native-release-manifest": Number(process.env.MANIFEST_ID), "native-signed-apt": Number(process.env.APT_ID)}
  };
  const removed = await deletePublishedArtifacts(receipt, expected, process.env.GH_TOKEN);
  console.log("rQuickShare: removed " + removed + " temporary GitHub archives after verified delivery and metadata");
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(err => {console.error(err.message);process.exitCode=1;});
}
