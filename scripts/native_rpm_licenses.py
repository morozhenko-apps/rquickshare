#!/usr/bin/env python3
"""Reproduce the license notices shipped by the locked Fedora candidate."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "native_desktop/packaging"
LICENSES = PACKAGING / "licenses"
POLICY = LICENSES / "fedora-policy.json"
SUPPLEMENTS = LICENSES / "supplements.json"
BUNDLE = LICENSES / "THIRD_PARTY_LICENSES.txt"
TARGET = "x86_64-unknown-linux-gnu"
MANIFESTS = ("core_lib/Cargo.toml", "native_desktop/Cargo.toml")
NOTICE_NAME = re.compile(r"^(licen[cs]e|copying|copyright|notice|authors)([-_.]|$)", re.I)
CRATE_KEY = re.compile(r"[A-Za-z0-9_-]+-[0-9][A-Za-z0-9.+-]*\Z")
PACKAGE_ROW = re.compile(r"([A-Za-z0-9_-]+) v([0-9][A-Za-z0-9.+-]*)(?: \([^\r\n]*\))?(?: \(\*\))?\Z")
TOKEN = re.compile(r"[A-Za-z0-9.+-]+|[()]")
MAX_NOTICE = 256 * 1024
# These sources are retained in the SRPM, but Fedora links the system D-Bus library.
SOURCE_ONLY_PREFIX = {"libdbus-sys-0.2.5": "vendor/dbus/"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stable_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def normalize(expression):
    require(isinstance(expression, str) and expression.strip(), "Missing license expression")
    return " ".join(expression.replace("/", " OR ").split())


def parse_expression(expression):
    """Parse the SPDX AND/OR/WITH subset used by the locked manifests, without eval."""
    expression = normalize(expression)
    tokens = TOKEN.findall(expression)
    require("".join(tokens) == re.sub(r"\s", "", expression), "Unexpected SPDX characters")
    i = 0

    def take(value=None):
        nonlocal i
        require(i < len(tokens) and (value is None or value == tokens[i]), "Malformed SPDX expression")
        token = tokens[i]
        i += 1
        return token

    def atom():
        if i < len(tokens) and tokens[i] == "(":
            take("(")
            value = disjunction()
            take(")")
            return value
        term = take()
        require(term not in {"AND", "OR", "WITH", "(", ")"}, "Invalid SPDX identifier")
        if i < len(tokens) and tokens[i] == "WITH":
            take("WITH")
            exception = take()
            require(exception not in {"AND", "OR", "WITH", "(", ")"}, "Invalid SPDX exception")
            term += " WITH " + exception
        return term

    def combine(operator, read):
        operands = [read()]
        while i < len(tokens) and tokens[i] == operator:
            take(operator)
            operands.append(read())
        if len(operands) == 1:
            return operands[0]
        flattened = []
        for operand in operands:
            if isinstance(operand, tuple) and operand[0] == operator:
                flattened.extend(operand[1:])
            else:
                flattened.append(operand)
        distinct = sorted(set(flattened), key=render_expression)
        return distinct[0] if len(distinct) == 1 else (operator, *distinct)

    def conjunction():
        return combine("AND", atom)

    def disjunction():
        return combine("OR", conjunction)

    value = disjunction()
    require(i == len(tokens), "Trailing SPDX tokens")
    return value


def render_expression(node):
    if isinstance(node, str):
        return node
    operator, *children = node
    return "(" + f" {operator} ".join(render_expression(child) for child in children) + ")"


def expression_terms(node):
    if isinstance(node, str):
        return {node}
    return set().union(*(expression_terms(child) for child in node[1:]))


def binary_license_clauses(graph, additional):
    # Fedora treats each OR group as a single license for enumeration. Preserve
    # all allowed alternatives, even when choosing one would be algebraically simpler.
    clauses = set()
    for expression in [*graph.values(), *additional]:
        node = parse_expression(expression)
        if isinstance(node, tuple) and node[0] == "AND":
            clauses.update(node[1:])
        else:
            clauses.add(node)
    return sorted(clauses, key=lambda node: (node != "GPL-3.0-only", isinstance(node, tuple), render_expression(node)))


def file_bytes(path):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= MAX_NOTICE,
            "Unsafe or empty license document")
    data = path.read_bytes()
    data.decode("utf-8")  # The exact audited text set is UTF-8; do not silently transcode.
    return data


def read_supplements(license_root):
    require((license_root / "supplements").is_dir() and not (license_root / "supplements").is_symlink(), "Unsafe supplements directory")
    metadata = json.loads((license_root / SUPPLEMENTS.name).read_text())
    require(metadata.get("schema") == 1 and isinstance(metadata.get("files"), dict), "Invalid supplement inventory")
    by_crate = {}
    for relative, item in sorted(metadata["files"].items()):
        path = Path(relative)
        require(len(path.parts) == 2 and path.parts[0] == "supplements" and re.fullmatch(r"[A-Za-z0-9_.-]+", path.name),
                "Unsafe license supplement path")
        data = file_bytes(license_root / path)
        require(digest(data) == item["sha256"] and item["source"].startswith("https://"), "License supplement mismatch")
        for crate in item["crates"]:
            require(CRATE_KEY.fullmatch(crate), "Invalid supplement crate identity")
            by_crate.setdefault(crate, []).append((relative, data))
    require({p.name for p in (license_root / "supplements").iterdir()} ==
            separated_names(metadata["files"]), "Unexpected supplement file")
    return by_crate


def separated_names(paths):
    return {Path(path).name for path in paths}


def crate_documents(directory, metadata):
    documents = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if path.is_file() and (NOTICE_NAME.match(path.name) or
                              any(part.lower() == "licenses" for part in relative.parts[:-1])):
            documents[relative.as_posix()] = file_bytes(path)
    declared = metadata.get("license-file")
    if declared:
        relative = Path(declared)
        require(not relative.is_absolute() and ".." not in relative.parts, "Unsafe declared license file")
        candidate = directory / relative
        require(candidate.resolve().is_relative_to(directory.resolve()) and not any((directory / Path(*relative.parts[:i])).is_symlink() for i in range(1, len(relative.parts) + 1)),
                "Unsafe declared license path")
        documents[relative.as_posix()] = file_bytes(candidate)
    return documents


def read_vendor(root, license_root):
    supplements = read_supplements(license_root)
    vendor = root / "vendor"
    require(vendor.is_dir() and not vendor.is_symlink(), "Missing locked vendor directory")
    crates = {}
    for directory in sorted(vendor.iterdir()):
        require(directory.is_dir() and not directory.is_symlink(), "Unexpected vendor entry")
        metadata = tomllib.loads((directory / "Cargo.toml").read_text())["package"]
        key = metadata["name"] + "-" + metadata["version"]
        require(CRATE_KEY.fullmatch(key) and directory.name == key and key not in crates, "Unexpected vendor identity")
        expression = normalize(metadata.get("license"))
        docs = crate_documents(directory, metadata)
        for relative, data in supplements.get(key, []):
            require(relative not in docs, "Duplicate supplement path")
            docs[relative] = data
        require(docs, "No source license document for " + key)
        crates[key] = (expression, docs)
    require(set(supplements) <= crates.keys(), "Stale license supplement")
    return crates


def linked_packages(output):
    """Parse Cargo package identities independently of display license formatting."""
    packages = set()
    for line in output.splitlines():
        if not line.strip():
            continue
        match = PACKAGE_ROW.fullmatch(line)
        require(match is not None, "Unexpected linked package identity")
        name, version = match.groups()
        packages.add(name + "-" + version)
    require(packages, "Empty linked dependency output")
    return packages


def linked_graph(root, crates):
    # Cargo chooses the actual target-specific linked package set. Licensing
    # comes from the same locked vendored package manifests that supply notices.
    declarations = {key: declared for key, (declared, _) in crates.items()}
    for manifest in MANIFESTS:
        package = tomllib.loads((root / manifest).read_text())["package"]
        key = package["name"] + "-" + package["version"]
        require(key not in declarations, "Project crate shadows a vendored identity")
        declarations[key] = normalize(package.get("license"))

    graph = {}
    dbus_manifests = []
    for manifest in MANIFESTS:
        command = ["cargo", "tree", "--color", "never", "--locked", "--offline", "--manifest-path", manifest,
                   "--target", TARGET, "--edges=no-build,no-dev,no-proc-macro", "--prefix", "none", "--format", "{p}"]
        output = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True).stdout
        packages = linked_packages(output)
        require(packages <= declarations.keys(), "Linked package has no locked license declaration")
        graph.update({key: declarations[key] for key in packages})
        if any(key.startswith("libdbus-sys-") for key in packages):
            dbus_manifests.append(manifest)
    # The nested vendored dbus source is present in Source0 but must not be used by this RPM.
    require(dbus_manifests, "D-Bus dependency scope changed")
    for manifest in dbus_manifests:
        command = ["cargo", "tree", "--color", "never", "--locked", "--offline", "--manifest-path", manifest,
                   "--target", TARGET, "-e", "features", "-i", "libdbus-sys"]
        output = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True).stdout
        require('libdbus-sys feature "vendored"' not in output and 'libdbus-sys feature "pkg-config"' in output,
                "D-Bus license scope changed")
    return graph


def inventory(crates):
    return {key: {"license": expression, "documents": {path: digest(data) for path, data in sorted(docs.items())}}
            for key, (expression, docs) in sorted(crates.items())}


def render_notice(graph, crates):
    """Keep exact document bytes, deduplicating only byte-identical license text."""
    texts = {}
    index = ["rQuickShare Native — Fedora x86_64 dependency notices", "",
             "This document maps locked, linked Rust dependencies to their declared license alternatives and the original license/notice texts.",
             "Source-only crates and system libraries are not listed as linked code. The source archive retains their own notices and supplements.",
             "Identical documents share one SHA-256 reference; each crate retains its own association.", ""]
    for key, expression in sorted(graph.items()):
        if key not in crates:
            continue  # the two project-owned packages use the separate project LICENSE
        declared, docs = crates[key]
        require(declared == expression, "Linked and vendored declarations differ: " + key)
        index.append(f"{key}: {expression}")
        for relative, data in sorted(docs.items()):
            if key in SOURCE_ONLY_PREFIX and relative.startswith(SOURCE_ONLY_PREFIX[key]):
                continue
            sha = digest(data)
            texts[sha] = data
            index.append(f"  {relative}: {sha}")
        index.append("")
    out = bytearray(("\n".join(index) + "\nOriginal license and attribution texts, by SHA-256\n").encode())
    for sha, content in sorted(texts.items()):
        out.extend(f"\n----- {sha} -----\n".encode())
        out.extend(content)
        out.extend(b"\n")
    return bytes(out)


def derive(root, license_root, policy):
    require(policy.get("schema") == 1 and policy.get("target") == TARGET, "Invalid Fedora license policy")
    locks = {str(Path(manifest).with_name("Cargo.lock")): digest((root / manifest).with_name("Cargo.lock").read_bytes())
             for manifest in MANIFESTS}
    crates = read_vendor(root, license_root)
    graph = linked_graph(root, crates)
    require(set(graph) - set(crates) == set(policy["project_crates"]), "Unexpected unvendored linked dependency")
    clauses = binary_license_clauses(graph, policy["additional_content_licenses"])
    legal = policy["fedora_license_data"]
    code_allowed = set(legal["allowed_code"])
    content_allowed = set(legal["allowed_content"])
    require(content_allowed <= set(policy["additional_content_licenses"]), "Content-only license used as code")
    require(all(expression_terms(parse_expression(expression)) <= code_allowed for expression in graph.values()),
            "Unapproved linked SPDX operand")
    require(all(expression_terms(clause) <= code_allowed | content_allowed for clause in clauses),
            "Unapproved binary SPDX operand")
    require(all(expression_terms(parse_expression(declared)) <= code_allowed for declared, _ in crates.values()),
            "Unapproved declared source SPDX operand")
    binary = [render_expression(clause) for clause in clauses]
    result = {"locks": locks, "linked_count": len(graph), "vendor_count": len(crates),
              "graph_sha256": digest(stable_json(graph)), "source_inventory_sha256": digest(stable_json(inventory(crates))),
              "binary_licenses": binary}
    bundle = render_notice(graph, crates)
    result["bundle_sha256"] = digest(bundle)
    return result, bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--license-root", type=Path, default=LICENSES)
    parser.add_argument("action", choices=("prepare", "verify"))
    args = parser.parse_args()
    policy_file = args.license_root / POLICY.name
    policy = json.loads(policy_file.read_text())
    result, bundle = derive(args.root, args.license_root, policy)
    target = args.license_root / BUNDLE.name
    if args.action == "prepare":
        # Explicit maintainer-only regeneration; the build uses verify, never modifies policy.
        policy["binary_licenses"] = result["binary_licenses"]
        policy["evidence"] = result
        policy_file.write_text(json.dumps(policy, indent=2, sort_keys=True) + "\n")
        target.write_bytes(bundle)
    else:
        require(policy.get("evidence") == result and policy.get("binary_licenses") == result["binary_licenses"] and target.read_bytes() == bundle, "Fedora license evidence or notice bundle changed; review and regenerate")
        spec = (args.root / "native_desktop/packaging/rquickshare-native.spec").read_text()
        actual = re.findall(r"^License:\s*(.+)$", spec, re.M)
        require(actual == [" AND ".join(policy["binary_licenses"])], "RPM License tag differs from the audited license policy")
    print(f"PASS Fedora license evidence: {result['linked_count']} linked packages, {result['vendor_count']} vendored crates")


if __name__ == "__main__":
    main()
