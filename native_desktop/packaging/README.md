# Native Debian package

The native package builds locked GTK4/Layer Shell binaries and a user-session daemon, D-Bus/application assets and Dolphin Send integration. Build and verification stage/extract/check files only; they do not install or activate services.

## Build and verify

With Rust >=1.93, Python >=3.11 and Debian development libraries/tools installed, from the repository root:

```sh
python3 scripts/native_deb.py build
python3 scripts/native_deb.py verify /path/to/generated-package.deb
```

Use the actual generated package path. `--output DIRECTORY` selects the output location. `build --profile dev` explicitly produces a development artifact rather than a release build. Runtime dependencies are derived from the ELF binaries using Debian tooling; unresolved library metadata must fail. Build-environment ABI determines compatibility; Ubuntu 26.04 amd64 does not imply support for older Ubuntu or other architectures.

Verification checks the neighboring SHA256 sidecar, exact package content, modes, dependencies and native identity, plus offline extracted help/settings checks. It does not prove installation or peer behavior.

Both native package formats use the same validated AppStream component and
launcher identity. New Debian candidates include the exact component under
`/usr/share/metainfo/`. Offline source validation checks its identity and
`appstreamcli` checks its schema; package verification admits only the exact
source bytes and mode. Authenticated historical Debian releases 1.0.0-1,
1.0.1-1 and 1.0.2-1 predate this component and may omit it only in
explicit non-executing historical verification; any present component must
still match the exact current asset. No existing artifact
is rewritten or new platform support inferred. Installed verification remains
a separate acceptance gate.

## Fedora dependency notices

The Fedora build vendors the exact locked core and desktop graphs. Its source
archive preserves original crate notices and version-specific verified upstream
supplements for crates that omit them from their published source. The binary
RPM includes a reproducible dependency notice document for the x86_64 Linux
non-build, non-dev, non-proc-macro dependency graph, with original notice bytes
and distinct crate/version mappings. The locked graph, input sources and
checked-in generated document are verified again inside the offline RPM build.
The RPM License tag accounts for the compiled graph and additional compiled
data and application content, rather than describing only the project's GPL
license or incorrectly treating every source-only crate as linked. Record
additional embedded material and sources explicitly when the dependency graph
changes. No license grant or copyright ownership is invented for upstream code.
The shared project license and AppStream declaration remain unchanged.

When the Cargo locks or vendor inventory change, use a disposable exact source
checkout with the same Fedora target and build features. Vendor both locked
manifests using the package builder's command, review the Fedora license data
and any upstream notices, then run `python3 scripts/native_rpm_licenses.py
prepare` in the source checkout. Review the generated policy and notice changes
and synchronize the RPM License expression with the policy, retaining allowed
SPDX alternatives. Run `python3 scripts/native_rpm_licenses.py verify` against
the locked vendor inventory; the build never regenerates the policy or fetches
license supplements. The policy records the version-specific source checks
and embedded-content rationale; it is not a legal certification.

## Package and service contract

The native package is `rquickshare-native` and owns `/usr/bin/rquickshare` and its daemon, helper and desktop integration. Its declared Conflicts/Replaces support a reviewed migration from overlapping `rquickshare` packages; never install competing owners. Upgrade GUI and daemon together. Preserve settings and validate migration, upgrade and removal.

The native user-session service owns daemon and desktop lifecycle. Login startup is disabled by default; Settings > General > Start at sign-in enables future sessions explicitly. Disabling it leaves current transfers and services running. No package build or installation automatically enables services or starts inactive user sessions. The stable 1.0.2-1 to 1.0.3-1 upgrade has a one-time exception: already-running package-owned user services are gracefully restarted after unpacking, which may interrupt active transfers. This does not apply to subsequent upgrades. The sandboxed preview helper has bounded input/output and no unsandboxed fallback.

Dolphin uses the explicit local-file preparation entrypoint. Selection alone does not send; the user must choose the recipient and confirm.

## Updates and release

Stable packages include the exact two-worker readiness manifest and a configuration script that publishes its verified receipt only after both executables match. The script does not start, enable or stop user-session services; the session owns safe replacement. The version-specific 1.0.3 migration remains the explicit exception. Historical and development package handling remains separate.

APT owns native package updates; the application does not download or install packages. A Debian revision is tracked in `release.toml`; a new artifact at the same product version must use a new revision. Never overwrite published bytes. Signed archive, immutable package verification and owner-authorized release gates are defined in [Operations](../../docs/RQUICKSHARE_OPERATIONS.md). Installed acceptance is separate; see [Testing](../../docs/RQUICKSHARE_TESTING.md).
