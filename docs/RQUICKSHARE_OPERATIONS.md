# rQuickShare operations

## Development

Develop on `dev`; `master` is the reviewed protected release branch. Keep source/configuration and prose changes separate. Use locked dependencies and the applicable toolchain; see [BUILD.md](../BUILD.md), [native development](../native_desktop/README.md) and [native packaging](../native_desktop/packaging/README.md).

Native builds require Rust >=1.93, GTK4 >=4.12 and Layer Shell development dependencies, Python >=3.11 and Debian packaging tools. From the repository root:

```sh
cargo +stable build --locked --manifest-path native_desktop/Cargo.toml
python3 scripts/native_deb.py build
```

A build stages and checks artifacts without installing or enabling services. Do not run competing sharing services or use elevated privileges for the user-session daemon. Synthetic preview does not exercise actual sharing.

## Desktop startup diagnostics

The native worker checks the actual GTK display backend and Layer Shell support before connecting to sharing or tray services. A missing graphical display, a non-Wayland backend, and a Wayland compositor without Layer Shell produce distinct actionable stderr messages. Do not infer the available capabilities from a desktop name or environment variable. The launcher remains headless and uses the existing D-Bus activation path; when activation fails, inspect the package-owned desktop unit journal with `journalctl --user -u rquickshare-desktop.service -b`. Preview is a separate review mode, not a way to run sharing on an unsupported desktop. The supported platform definition remains unchanged.

## Distribution contract

The native package is `rquickshare-native` and installs the canonical `rquickshare` application. Native version tags use `native/vMAJOR.MINOR.PATCH`, independently of retained upstream versions. The Debian revision is tracked in `native_desktop/packaging/release.toml`; never replace published version bytes. A reviewed protected source revision and separate owner approval are required before tagging or publication.

One immutable DEB serves direct HTTPS downloads and signed flat APT acquisition. Direct installation does not silently enroll an APT source. Preserve package identity, upgrade compatibility and scoped archive trust; use the signed index and verified package checksum. The public download entry is [Download rQuickShare](https://morozhenko.com/rquickshare/install/linux). Release notes advertise supported platforms and verified versioned artifact links, not a directory listing.

Publication must verify exact source, package, signatures, indexes, complete artifact hashes and public readback. Conflicting or uncertain results stop publication; do not overwrite immutable artifacts or bypass trust checks. A successful build alone is not a public release. The manually requested unsigned native package smoke transports only the verified amd64 DEB and its checksum, plus the three unsigned APT metadata files, with one-day expiry. The duplicate package staged locally to verify the unsigned index is not uploaded; an offline consumer can reconstruct the snapshot from the exact DEB and metadata. This candidate workflow does not install, sign or publish packages. Its isolated Python contract-test environment uses the pinned CI requirements (including the workflow parser); publication-only environments remain on the narrower R2 runtime requirements. The latest pointer is advisory, not authority to replace verified metadata. New signed archive metadata has no Valid-Until; signatures and exact package hashes remain required, but time-bounded replay protection is not provided. Approved metadata reissue must preserve original package and source identity. Recovery requires authenticated prior state; do not infer an empty archive from an error. Verify a previous signed package against its authenticated index and exact historical asset identity, not the current candidate's documentation bytes. Keep current candidate asset checks strict; any historical asset difference must be explicitly version-bound and independently validated.

Publish immutable objects conditionally, compare prior authenticated state before changing mutable metadata, and verify completed public readback before advancing the release pointer or cleaning temporary artifacts. Sign only with the approved delegated signing authority; private primary and recovery material must not enter CI or distribution. Recovery tooling must validate exact encrypted-backup inventory, integrity and the intended public authority in isolated disposable environments; never overwrite active key profiles or terminate unrelated processes. The release tooling and its tests own the exact executable contracts.

The tagged native release requires finalized English user-facing notes in `release/notes.json` (`version` and `notes`, matching the exact native version, 1–500 Unicode characters). An authorized tagged release enables both native amd64 DEB and validated Fedora 45 x64 RPM with its corresponding immutable source RPM. The Debian and Fedora packages and sidecars cross the build gate by distinct exact artifact IDs; the temporary manifest freezes all file digests, source identity and notes. Delivery revalidates the manifest. GitHub Release is text-only; conflicting existing metadata fails closed. Signing freezes the exact candidate and authenticated previous public APT metadata, source and package digests, and previous latest-pointer identity; delivery restores the previous immutable package bytes and verifies the approved public keyring and snapshot digest. No package duplicate or private key material enters snapshot transport. A delivery retry permits only the original or exact candidate index and pointer state, checks committed objects without rewriting them, and fails closed on conflicts or nonadvancing signing identities. The protected signing and delivery jobs use existing approval boundaries; no new provider grants are implied. Cleanup follows verified archive acquisition and metadata readback, deleting only exact run-owned temporary artifact IDs with one-day expiry. Before the first deletion, every frozen ID omitted from the run listing must independently return 404 from its exact artifact endpoint. After a successful deletion or an already-absent response, an exact artifact-ID GET must return 404. The final run listing may contain stale rows only for IDs independently confirmed absent and still matching the admitted name, run and source revision; any other remaining target or identity conflict fails closed. Expired snapshots require explicit reconciliation before any new release attempt. Native and live publication acceptance remain separate.

The next authorized forward native release uses common public manifest schema 2
with the exact verified native DEB descriptor and Debian revision. Recovery and
signing admission accept previous schema 1 and schema 2 only against the
authenticated signed APT package identity. A same-version signed-index refresh
verifies and retains the exact already-published pointer bytes, including legacy
schema 1; it never migrates or replaces the accepted pointer. Signed APT and
existing immutable paths stay unchanged. No new platform or release is enabled.

Keep signing custody, operational credentials, infrastructure layout and recovery procedures outside public documentation. No production write, signing or tag without explicit authorization. Release workflows and distribution scripts are the executable contracts.

## Maintenance

Review applicable runtime, development, build, packaging and CI dependencies periodically, before publication and after relevant changes/advisories. Retain private evidence of source identity and results. Do not schedule recurring jobs or suppress findings without approval. Use [Testing](RQUICKSHARE_TESTING.md) for gates; [Status](RQUICKSHARE_STATUS.md) owns current limitations.

## Installed upgrade lifecycle

One-time exception for the stable 1.0.2-1 to 1.0.3-1 upgrade: interrupted active transfers are accepted by the owner. The 1.0.3-1 package contains an exact version-gated post-install migration, confined to already active, verified package-owned systemd user services in existing login sessions. It requests a grouped graceful restart without changing enablement, deleting data or starting inactive sessions. Local policy denial, unknown ownership, unmanaged workers and unconfirmed replacement must not be bypassed by signalling arbitrary processes. This exception is not present in debug builds or subsequent packages. A real installed upgrade remains required acceptance evidence. Obtain its exact previous amd64 DEB with `scripts/native_candidate_acquire.py`: the checked-in public archive key and an isolated APT configuration authenticate the expected version, indexed size and digest, published checksum and historical package contents. The helper only returns verified package files in a new local directory; it cannot install packages or change host APT state. A newer or unavailable signed index is not evidence for the required historical baseline.

For all other upgrades, package installation must remain independent of user-session activation. An upgrade must not start services for logged-out users, change opt-in login startup, or terminate admitted transfers. A running session may temporarily retain its old executables while draining work; this is not a completed runtime upgrade. The transition must prevent new work from entering the draining generation, preserve pending consent and prepared selections or explicitly defer the transition, and coordinate desktop and daemon ownership before admitting work in the new generation. An idle observation alone is insufficient because admission can race with shutdown. Do not use a privileged maintainer script to enumerate or restart arbitrary user managers.

Stable native DEB packages carry a versioned readiness manifest containing the exact SHA-256 digests of the desktop and daemon executables. The package's configuration script validates both installed files against the manifest and atomically publishes the root-owned readiness receipt under the package's system state directory; it never activates a user session. Removal clears only that package-owned receipt. A missing, stale, malformed, or mismatched receipt is not evidence that the new generation is ready. Debug packages and historical builds before the readiness contract do not publish a receipt. The one-time migration remains separate and version-gated.

The running session uses its existing authenticated idle-restart operation and process ownership checks. The desktop defers automatic restart while a preparation, consent, user dialog, unsaved input or transfer may still be active; an idle preparation reservation fences new local work during the attempt. The daemon verifies true quiescence and fences session admission atomically, not merely an empty UI snapshot. A configuration-only, stopped daemon with unreadable or invalid settings must also be eligible for a verified package replacement: settings and file operations must be idle, the replacement monitor must have a valid ready receipt, and the same runtime admission fence applies. This permits updated executables to recover a stopped service without modifying or resetting its settings. Ordinary settings restarts retain their existing configuration checks. With no existing desktop worker, the daemon may replace its own verified idle generation without activating the desktop. An accepted transition joins local work before executable replacement and only admits work through the new service owner; an uncertain or busy transition defers without force termination or replay.

The implementation must establish a session-owned admission and quiescence boundary before replacing running processes. If quiescence or ownership cannot be established, defer rather than force termination. Preserve settings and login preferences; do not replay transfers. Verify idle and busy upgrades from the previous installed package, concurrent launches, interrupted transitions and eventual replacement of both stale executables. Rollback must preserve the existing no-automatic-start package behavior and must not require terminating active transfers. This is the required design boundary, not evidence that automatic upgrade coordination is implemented.


## Fedora 45 KDE Wayland candidate

The Fedora qualification is a separate Linux package target, not a change to the
currently published Ubuntu DEB or the stage-0 release gate. Build x86_64 on the
verified Fedora 45 ABI from the locked core and native GTK source. Produce an
RPM and a corresponding source RPM from a frozen source archive including the
locked Cargo vendor tree; the RPM build itself is offline. The frozen Git source
archive must contain the complete native RPM Python module set and the locked
license inventory; reject incomplete archive inputs before the native build. Preserve Fedora hardening flags while excluding debug sections from candidate binaries before hashing the readiness payload. Retain the existing
application, executable, D-Bus, systemd user-unit and Dolphin identities. Use
Fedora package dependencies, automatic ELF dependency discovery, GPL attribution
and one accurate AppStream component. No competing owner or new updater.

The RPM must publish the same two-worker readiness receipt after the transaction
has installed both exact bytes, without starting, enabling, stopping or enumerating
user services. Clear only the owned receipt on final erase; do not carry the
Debian-only 1.0.2-1 migration exception into the RPM. Preserve the existing
session-owned idle transition, consent and active-transfer safety. The RPM release
suffix is channel-specific; the readiness generation uses the existing canonical
application version and numeric revision. Do not mix package generations or weaken
sandboxing, broker ownership or SELinux. Source-package and RPM payload, mode,
identity, dependencies, receipt, real install/reinstall/purge and offline loader
checks precede KDE Wayland/Layer Shell, tray, D-Bus, Dolphin, Bubblewrap/Glycin and
peer acceptance in an isolated Fedora desktop. For full-payload transactions,
clear the minimal Fedora container's `nodocs` transaction flag so that `%doc`
files are installed and verified alongside mandatory runtime and license files.
In Fedora's real Plasma Wayland login, the D-Bus broker may omit the optional
`SystemdActivation` feature label. Verify the exact activatable service names,
`StartServiceByName` results and actual systemd-owned installed processes,
not the label alone. Preserve the package-owned generic Fedora systemd service
drop-in; verify its ownership and content, effective unit command, stop timeout,
restart and signal policy, and reject unexpected user or product overrides.
Actual upgrade to a distinct future released RPM requires its own evidence. The first candidate workflow is
manual and nonpublishing, with no secrets or provider mutation. The official tag workflow uses the same pinned Fedora build and isolated transaction before the aggregate gate. The candidate, tag workflow and signed COPR native gate use the same verified official Fedora-release-signed 45-1.4 x86_64 OCI archive helper from [Security's distribution plan](https://github.com/morozhenko-apps/security/blob/dev/plans/DISTRIBUTION.md), verify the exact signed archive and config identity, and run only that verified local image without registry fallback. Review and synchronize approved new signed image bytes; keep Fedora major and all native transaction and signature checks. R2 immutable release objects are the DEB, binary RPM and SRPM plus exact SHA-256 sidecars. Public latest schema 2 exposes the DEB and exact RPM desktop descriptors, not SRPM. APT signing and refresh remain exclusively DEB authority; the previous signed DEB projection is compared and the retained RPM and sidecar are independently read back, with the accepted latest pointer bytes preserved exactly during refresh. COPR uses the immutable SRPM and separate protected admission and submission; no provider writer is implied by the official tag. Add public Fedora
support and COPR publication only after the required native and release gates.
Rollback removes the independent candidate tooling without changing DEB assets or
the established release path. See [#103](https://github.com/morozhenko-apps/rquickshare/issues/103).

## Independent COPR preparation and first submission

The Fedora source RPM for COPR is the exact immutable official R2 release
source RPM, with its adjacent checksum. Never reconstruct it from a binary or
another archive, repackage it, or use an unreleased candidate. Admit only the
successful official native tag workflow of the same repository and exact
annotated tag commit currently advertised in the validated public pointer.
Verify the published binary RPM descriptor, binary/source package identities
and source checksum; reject a changed pointer or mismatched bytes. The source
RPM is not a consumer download descriptor.

The separate manual COPR workflow defaults to read-only preparation and status.
Its protected first-submission job requires the master branch, explicit first
submission input, enabled repository switch, protected environment approval and
credentials scoped to that step. Submit only to the exact approved Fedora 45
x86_64 project with network builds disabled and an empty authenticated inventory.
Do not retry a possibly accepted POST: reconcile provider state before any
further action. Reruns and prior started first-submission attempts must not
submit again. Submission and successful build are not publication or native
acceptance. Source preparation uses temporary run-owned artifacts with one-day
retention. No destination provisioning, credentials or provider settings are
changed by this workflow. Public RPM verification and repository acceptance
remain separate read-only gates.

The separate read-only publication gate admits the exact successful official
release and one succeeded COPR build ID. The provider may report the source
version as `version-revision` (without a distribution suffix) or the exact
`version-revision.fc45`; both are only metadata representations, not alternative
RPM identities. Require the exact build-specific source URL and compare its RPM
bytes with the official immutable R2 source checksum and recheck the release
pointer before accepting the source. The rebuilt binary is a distinct COPR
artifact: use its independently observed repository RPM SHA-256 and exact
public signing-key fingerprint, never the canonical R2 binary digest. Verify
the signed Fedora 45 repository package, exact NEVRA and source package
identity. Its canonical repository RPM URL may be served directly or follow
only the exact COPR repository-to-public-Pulp path mapping, then its official
HTTPS object storage redirect with a valid presigned query. The object path
must bind the independently expected binary SHA-256, with the exact legacy
presigned query field set and numeric expiration. Require the final HTTP 200
without further redirects, do not forward credentials or log the signed query,
and preserve the package digest and signature gates. Install and
reinstall it through DNF in a disposable hosted
container, verify the package-owned payload and readiness receipt against the
exact released source snapshot, check offline loaders and removal, and retain
synthetic user data. The gate uses no provider write credentials. It does not
establish graphical desktop or peer-transfer acceptance. Refuse an unexpected
provider inventory, source URL, package location, key, digest or transaction;
never weaken verification or repeat a submission to resolve a readback failure.

### Routine populated COPR updates

Keep the first-submission and manual read-only verification lanes unchanged. The separate automatic update lane is disabled unless `COPR_UPDATE_ENABLED` is exactly `true`. Admit only a completed successful `Publish rQuickShare` native tag workflow of this repository, with the exact current protected `master`, annotated `native/v` tag, complete configured release pointer and text-only release metadata. A historical release is not an update catch-up candidate; in particular, the first accepted build must not be resubmitted.

The writer requires the existing protected COPR environment, independent configured public signing-key fingerprint, and an exact prepared official immutable SRPM receipt. It compares the authenticated complete populated build inventory and bounded checksum-verified public RPM repository metadata using numeric version and revision ordering. Reject missing, duplicate, contradictory, same/newer or unresolved versions, active builds and a changed baseline; preserve every existing package. Recheck release, artifact identity and project state before the only permitted POST. Durable GitHub workflow/job identity and the pre-upload intent preclude replay; ambiguity requires read-only reconciliation, never another upload. A failed prior writer blocks newer updates until its source, public RPM and signed transaction are independently proved by a matching read-only recovery run.

A successful submission is not verified publication. Require the exact provider source checksum, the independently observed public rebuilt RPM digest and approved signing key, and the existing disposable native signed DNF install/reinstall/removal gate using the exact tagged source. The workflow retains only the prepared public SRPM, checksum and receipt for one day; successful native acceptance deletes the exact run-owned artifact. No deploy, release promotion, tag, configuration activation, first build or provider operation is authorized merely by this source contract. Acceptance of an actual future RPM and physical desktop/peer/upgrade verification remain separate.

## Platform delivery after Linux stabilization

Follow the [rollout order](RQUICKSHARE_STATUS.md#platform-rollout) and [release contract](RELEASE_CONTRACT.md). Keep new targets disabled for the current release. Introduce target checks only with the corresponding implementation and approved build capacity. Keep Linux defaults unchanged.

| Target | Build and installed acceptance | Distribution option to evaluate |
| --- | --- | --- |
| Linux x86_64 | Existing native DEB and user-session upgrade checks | Existing direct download and APT |
| Windows 11 x64 | Native MSVC build, signed installer, upgrade and removal | Select one installer format before evaluating WinGet |
| macOS ARM64 | Native app bundle, signing, notarization, install and replacement | DMG before evaluating Homebrew Cask |

### Native Windows MSVC CI gate (Stage 3 / Stage 4A)

`.github/workflows/windows-host-ci.yml` runs on `windows-latest` with the stable `x86_64-pc-windows-msvc` toolchain, locked dependencies and `protoc` on `PATH`. It triggers on pushes to `feat/**`, on pull requests targeting `dev` or `master`, and on manual dispatch; it uses read-only `contents` permission, publishes no artifacts and performs no release action.

From `core_lib`, the gate executes the native Windows runtime tests and binaries:

- Stage 3 storage: `cargo test --lib --locked receive::windows::tests` (NTFS safe receive, junction/reparse rejection, TOCTOU, publication and cleanup) and `cargo test --lib --locked platform::windows_source::tests` (outgoing held-source authority).
- Windows filename validation: `cargo test --lib --locked given_windows_`. The `platform::windows_name` module has no inline test module; its portable validation tests live in `platform::tests` under names starting with `given_windows_`.
- Stage 4A host: `cargo test --lib --locked windows_host::` in default and `--no-default-features` modes (evaluation IPC framing, version negotiation, correlation, bounded event queues, lifecycle, and the Windows named-pipe, per-user DACL, caller SID/session, remote-client rejection and single-instance tests).
- Diagnostics: `cargo test --lib --locked diagnostics::`.
- Binaries: `cargo build --locked --bin rquickshare-lan-diag --bin rquickshare-win-host`, then `rquickshare-lan-diag.exe --json --check-lan` and `rquickshare-win-host.exe --smoke-self-check`. The smoke check resolves the current user SID, builds the per-user security descriptor and acquires the single-instance mutex; it does not print the raw SID.

A passing run raises these native Windows checks to `RUNTIME VERIFIED`. It does not establish `ACCEPTED`: physical Android LAN peer interoperability, interoperability with a C# `System.Text.Json` IPC client, the WinUI 3 shell and a signed installer remain separate open gates. A Windows GNU cross-build from Linux is not a substitute for this gate.

Separate core and adapter checks, UI builds, packaging, installed tests, physical exchanges and public verification. A cross-build proves compilation only. Give each platform a separate delivery job and result. Use separate release scopes when platforms need independent schedules. Within one frozen release every enabled target must pass the shared pre-delivery gate. Preserve independent destination results and retry only outstanding work.

Before enabling a platform, define package identity, update ownership, active-transfer behavior and recovery to a compatible signed build. Verify single-instance startup, opt-in login, clean removal and settings preservation. If a stage regresses Linux, revert the isolated change before proceeding. Keep unaccepted targets out of release selection. Never downgrade storage safeguards or overwrite published artifacts to recover.
