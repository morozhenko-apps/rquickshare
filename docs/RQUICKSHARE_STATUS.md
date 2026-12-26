# rQuickShare status

## Published and candidate versions

The latest verified native Linux tag is `native/v1.0.2`. The development candidate is 1.0.3-1; it is not a published release. The current priority is the Linux upgrade and release, subject to installed acceptance and separate publication approval. [Release notes](https://github.com/morozhenko-apps/rquickshare/releases) own published changes. [Open issues](https://github.com/morozhenko-apps/rquickshare/issues?q=is%3Aissue+is%3Aopen) own the actionable backlog.

## Known limitations

- [#72: Running processes during package upgrades](https://github.com/morozhenko-apps/rquickshare/issues/72) requires installed migration and replacement evidence. Source changes alone do not close this gate.
- [#8: Bluetooth-to-Wi-Fi transfer upgrade](https://github.com/morozhenko-apps/rquickshare/issues/8) remains subject to session admission and intended-peer verification.
- [#16: Verified device grouping](https://github.com/morozhenko-apps/rquickshare/issues/16) requires authenticated route equivalence. Keep unverified routes separate.

## Fedora qualification

[#103](https://github.com/morozhenko-apps/rquickshare/issues/103) is a separately scoped Fedora 45 x86_64 KDE Wayland RPM candidate. It does not promote 1.0.3, invalidate the accepted DEB evidence or advance Windows/macOS portability. The native Fedora package candidate passed the source RPM and binary RPM byte/identity checks, clean installation, reinstallation, removal and offline loader verification. The exact candidate also passed an isolated real Fedora 45 Plasma Wayland session: Layer Shell, KDE StatusNotifierWatcher, D-Bus activation of both installed systemd user services, registered tray item, cold activation, Dolphin service-menu metadata and the actual Bubblewrap/Glycin preview decoder (valid and rejected input). The VM was removed after verification. Physical peer transfer, actual Dolphin send interaction, upgrade to a distinct RPM release, bundled dependency licensing review and release/provider acceptance remain separate gates. The published support matrix remains Ubuntu-only until those required checks pass.

## Platform rollout

Only stage 0 is active. Complete the Linux release before starting portability work. Advance one stage at a time with a scoped change, the [architecture boundaries](RQUICKSHARE_ARCHITECTURE.md#portable-service-design), [acceptance matrix](RQUICKSHARE_TESTING.md#platform-rollout-acceptance) and [delivery rules](RQUICKSHARE_OPERATIONS.md#platform-delivery-after-linux-stabilization). Stages describe dependencies, not release dates or authorization to publish.

| Stage | Scope and exit condition |
| --- | --- |
| 0. Linux 1.0.3 | Reconcile release-only changes before promotion. Verify installed 1.0.2 migration, subsequent idle replacement, cold start and transfer regressions. Complete approved signed release and verify public DEB and APT acquisition. |
| 1. Core portability | Inventory platform imports, Cargo features, build tools and dependencies. Isolate Unix file I/O and Linux-only services. Build the shared library for Linux x64, Windows x64 and macOS ARM64 without changing Linux defaults. |
| 2. Platform contracts | Extract service ownership, storage, settings, capabilities, commands and events behind the existing Linux adapter. Pass Linux parity checks before adding another host. |
| 3. Windows LAN | Prove two-way Quick Share with a minimal diagnostic host, safe Windows storage and physical peers. Exclude desktop polish and radios. |
| 4. Windows desktop | Complete the [native scope](RQUICKSHARE_PRODUCT.md#future-directions), Explorer integration and installed Windows acceptance. |
| 5. macOS LAN | Reuse the service with native storage and local-network permissions. Pass the macOS peer matrix before UI expansion. |
| 6. macOS desktop | Complete the menu bar, Finder integration, installed app and update acceptance. |
| 7. System AirDrop | Verify explicit outbound delegation on macOS. Keep inbound AirDrop and independent discovery out of scope. |
| 8. Connectivity | Address #8, then evaluate Windows and macOS BLE discovery, verified Wi-Fi transitions, Windows hotspot, QR discovery and #16 separately. Preserve LAN operation at every step. |
| 9. Linux AirDrop research | Decide feasibility from hardware, coexistence, privileges, consent and peer evidence. Record a no-go if requirements fail. |
| 10. Windows AirDrop research | Review Linux findings, then require independent evidence of a viable Windows transport on consumer hardware before proposing implementation. |


## Platform rollout addendum: external reference evaluation

This supplement preserves the original stage order, scope and exit gates. Only stage 0 remains active. The [asulwer fork](https://github.com/asulwer/rquickshare) is a design and test reference, not a replacement architecture or a source for direct code imports. Its documented capabilities and source modules are not independent acceptance evidence.

| Applicable stage | Additional evaluation |
| --- | --- |
| 1 | Compare maintained mDNS implementations; evaluate dual-stack discovery and a shared Cargo workspace without changing Linux defaults. Review dependency updates individually, not as a blanket upgrade. |
| 3 and 5 | Test LAN discovery with Android peers that temporarily lose their shared Wi-Fi connection when opening the sharing sheet; distinguish unavailable routes from empty discovery. |
| 6 | Evaluate Finder Share Extension integration, explicit file selection and held source authority. |
| 8 | Compare BLE advertising, GATT, MTU negotiation, Linux L2CAP, QR discovery, Windows hotspot and Wi-Fi Direct. Investigate transport feasibility before committing to adapter interfaces, without advancing implementation ahead of existing gates. Preserve authenticated peer binding, cancellation and LAN fallback eligibility. |
| Linux distribution and build maintenance | Evaluate Flatpak Background portal integration and Thin LTO separately from platform acceptance. |

Use the reference project's [known limitations](https://github.com/asulwer/rquickshare/blob/HEAD/KNOWN_ISSUES.md) to derive regression cases for radio coexistence, first-connection failure, out-of-order protocol messages and interrupted discovery. Verify observations independently. No AirDrop implementation is established by this reference.

### mDNS dependency evaluation

The current core manifest references Martichou's unsolicited-announcement fork. Compare the published [mdns-sd](https://crates.io/crates/mdns-sd) crate (the reference fork declares 0.21), a maintained upstream revision with a minimal independently implemented patch if necessary, and platform DNS-SD adapters if the portable library cannot meet the contract. Prefer a maintained published dependency with a reproducible lockfile.

Before selecting a replacement, inventory current API usage including forced re-announcement, compare upstream release notes and advisories, verify license and minimum Rust version, and test registration, re-announcement, browsing, removal, visibility changes, interface changes, IPv4/IPv6, malformed input, cancellation and shutdown. Confirm actual Android interoperability and Linux parity, then verify locked builds on Windows and macOS. Keep detailed security findings in restricted records. No dependency change or security conclusion is implied by this evaluation.

#### Current dependency and fork delta

`core_lib/Cargo.toml` depends on `mdns-sd` from `https://github.com/Martichou/mdns-sd`, branch `unsolicited`. `core_lib/Cargo.lock` pins revision `c3d6ec2e173ac2cf8306943f70026c37c2ab1dd7`, crate version `0.10.4`, license `Apache-2.0 OR MIT`, declared `rust-version` `1.61.0`.

That revision is two commits ahead of upstream `0.10.4` (`4d719a3`, "Bump up version to 0.10.4"):

| Commit | Date | Change |
| --- | --- | --- |
| `d7450208f4e834096bc15f2dba8f1f786c53fea1` | 2024-02-14 | Adds public `ServiceDaemon::register_resend(&self, fullname: &str)`. The internal `Command::RegisterResend` path already existed in `0.10.4` and sends an unsolicited response for a service already registered by this host. The fork only exposes that path. |
| `c3d6ec2e173ac2cf8306943f70026c37c2ab1dd7` | 2024-02-15 | Adds public `AddrType::{V4, V6, BOTH}` and changes `ServiceInfo::enable_addr_auto()` to `enable_addr_auto(addr_type: AddrType)`, filtering automatically inserted addresses by family. |

`core_lib` uses `register_resend` when a BLE event or receiver-refresh event asks to rebroadcast a visible service. The call site notes that Android may not see an mDNS service that was already running before Quick Share discovery started. Advertisement calls `.enable_addr_auto(AddrType::V4)`.

API surface used by `core_lib/src/hdl/mdns.rs` and `core_lib/src/hdl/mdns_discovery.rs`:

- `ServiceDaemon::new`, `register`, `register_resend`, `unregister`, `monitor`, `browse`, `shutdown`
- `ServiceInfo::new`, `enable_addr_auto(AddrType::V4)`, `get_fullname`, `get_hostname`, `get_port`, `get_addresses_v4`, `get_property`
- `ServiceEvent::ServiceResolved`, `ServiceRemoved`, `SearchStarted`, `SearchStopped`
- `AddrType`

#### Comparison

Sources checked on 2026-12-26: crates.io metadata and published crate sources for `mdns-sd 0.23.1`, `zeroconf 0.18.0`, `astro-dnssd 0.3.12` and `libmdns 0.10.1`; the local Cargo checkout of the fork; Microsoft Learn for `DnsServiceRegister`.

| Option | Maintenance | Linux / Windows / macOS | Windows runtime prerequisite | Forced re-announcement used by rquickshare | Dual-stack | License | Migration risk |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Current fork `Martichou/mdns-sd` `unsolicited` @ `c3d6ec2e` (`0.10.4`) | Git branch, not a published crates.io release. Last fork commits are dated 2024-02-14 and 2024-02-15. | Pure Rust. Upstream `0.10.4` lineage is the same library later maintained for Linux, Windows and macOS; this fork's runtime on Windows/macOS is unverified here. | No Bonjour install identified in the fork sources. | Public `register_resend` exists and is called by `core_lib`. | Fork can select `AddrType::V4`, `V6` or `BOTH`. rquickshare selects `V4` only. | `Apache-2.0 OR MIT`, compatible with `GPL-3.0-only`. | Baseline. Git dependency, older than current upstream. |
| Upstream `mdns-sd` `0.23.1` ([keepsimple1/mdns-sd](https://github.com/keepsimple1/mdns-sd), crates.io release 2026-12-18) | Published and recently released (`0.23.0` on 2026-12-14, `0.23.1` on 2026-12-18). Declared `rust-version` `1.71.0`. | README states support for macOS, Linux and Windows, and for IPv4 and IPv6. | README does not require Apple Bonjour. | No public `register_resend`. `register` documents re-announcing by calling `register` again. Internal `RegisterResend` remains private. Equivalence to the fork's public resend, including probe behavior, is unverified. | `enable_addr_auto()` takes no `AddrType` argument, so the fork call `enable_addr_auto(AddrType::V4)` does not compile unchanged. `get_addresses()` returns `ScopedIp`. | `Apache-2.0 OR MIT`. | API break on `enable_addr_auto`, missing public resend, many releases since `0.10.4`. |
| `zeroconf` `0.18.0` (crates.io updated 2026-04-07) | Published wrapper over Bonjour or Avahi. | Linux uses Avahi client libraries; Apple platforms use Bonjour. | README: Bonjour must be installed on Windows. | Platform DNS-SD wrappers do not expose the fork's `register_resend`. Android Quick Share re-announcement behavior is unverified. | Wrapper depends on the platform daemon. | LICENSE file is MIT. | Adds a Windows Bonjour installation requirement and native library linkage. |
| `astro-dnssd` `0.3.12` (crates.io updated 2026-12-11) | Published DNS-SD wrapper. | Linux links `avahi-compat-libdns_sd` or `dns_sd`. Apple uses Bonjour. Default Windows links `dnsapi`. | Default Windows build links `dnsapi` and does not require the Bonjour SDK. The `win-bonjour` feature requires `BONJOUR_SDK_HOME` and links `dnssd`. `DnsServiceRegister` is documented for Windows 10 desktop apps, library `dnsapi.lib`, DLL `dnsapi.dll`. Non-admin runtime is unverified. | No equivalent public forced-resend API was identified. `DnsServiceRegister` cannot change a registration in place; the wrapper de-registers and registers again to replace TXT. Android interoperability is unverified. | Browse comments mention IPv4 or IPv6 addresses; dual-stack behavior for Quick Share is unverified. | `MIT OR Apache-2.0`. | FFI, Avahi compatibility library on Linux, and unverified re-announcement semantics. |
| `libmdns` `0.10.1` (crates.io updated 2025-09-06) | Pure Rust responder. | Responder library; platform runtime not evaluated here. | No Bonjour requirement identified. | Public API registers and unregisters local services. No browse/discovery API was found in the inspected public surface, so it does not cover rquickshare discovery. | Not evaluated as a discovery replacement. | MIT. | Cannot replace browsing plus forced re-announcement without additional discovery code. |

The `mdns` crate `3.0.0` was last updated on crates.io on 2021-01-29 and is not treated as a maintained candidate.

#### Other Stage 1 evaluation items

- Dual-stack boundary: advertisement is IPv4-only via `enable_addr_auto(AddrType::V4)` in `core_lib/src/hdl/mdns.rs`; discovery candidates use `get_addresses_v4()` and `Vec<Ipv4Addr>` in `core_lib/src/hdl/mdns_discovery.rs`; the transport listener binds `0.0.0.0` in `core_lib/src/lib.rs`. Changing this is a separate behavior decision.
- Shared Cargo workspace: the repository has no root `Cargo.toml`. The architecture keeps one repository and says to extract crates only when a second implementation needs that separation. No workspace change is proposed here.

#### Migration decision, RFC 1035 TXT defect, and audit (`mdns-sd = "=0.23.1"`)

Approved migration (Option A): `core_lib/Cargo.toml` replaces the `Martichou/mdns-sd` `unsolicited` git fork with the published crates.io crate `mdns-sd = "=0.23.1"` (no fork or local patches), preserving strict IPv4-only operation, `identity::MAX_NAME_BYTES = 237`, saved settings, BLE/GATT behavior, UI, and repository layout (no Cargo workspace).

- **Legacy RFC 1035 TXT defect**: The old `mdns-sd 0.10.4` fork did not enforce the RFC 1035 §3.3.14 / RFC 6763 §6.1 255-byte limit per DNS TXT `<character-string>`, allowing `gen_mdns_endpoint_info` (previously capping raw names at 255 bytes -> 366-byte `n=...` TXT strings) to construct malformed >255-byte TXT properties. `mdns-sd 0.23.1` enforces the 255-byte limit strictly. `core_lib` now derives a named transport-layer mDNS limit (`MDNS_MAX_NAME_BYTES = 171`, derived from 255-byte TXT, 2-byte `n=`, Base64 4/3 expansion, and 18-byte header) and truncates only during mDNS serialization on a valid UTF-8 boundary, leaving `identity::MAX_NAME_BYTES = 237`, saved settings, endpoint IDs, and BLE/GATT unchanged.
- **Re-announcement equivalence**: Inspection of `mdns-sd 0.23.1` (`ServiceDaemon::register_service`, `send_unsolicited_response`, `DnsRegistry::is_probing_done`) confirms that calling `daemon.register(service_info)` for an already-active service refreshes IPv4 auto-addresses, passes probing immediately when SRV/TXT/A match active records, emits an unsolicited multicast response, and schedules the RFC 6762 §8.3 1-second repeat.
- **IPv4-only enforcement**: Both `MDnsServer` and `MDnsDiscovery` call `daemon.disable_interface(IfKind::IPv6)`; `MDnsServer` sets `service_info.set_interfaces(vec![IfKind::IPv4])` with `enable_addr_auto()`; `MDnsDiscovery` reads `ResolvedService::get_addresses_v4()`.
- **Transitive dependencies, licenses, and advisories**: `mdns-sd 0.23.1` (`Apache-2.0 OR MIT`) adds `socket-pktinfo 0.4.3` (`MIT`), updates `fastrand 2.3.0 -> 2.5.0` (`Apache-2.0 OR MIT`) and `flume 0.11.1 -> 0.12.0` (`Apache-2.0/MIT`), and removes 13 legacy/duplicate crates (`mdns-sd 0.10.4` git fork, `if-addrs 0.10.2`, `socket2 0.4.10`, `polling 2.8.0`, `bitflags 1.3.2`, `concurrent-queue 2.5.0`, `windows-sys 0.48.0`, `windows-targets 0.48.5`, and 7 `windows_* 0.48.5` targets). All licenses are compatible with `GPL-3.0-only`. Checked against RustSec (`rustsec.org/packages/*.html`): zero advisories apply to `mdns-sd 0.23.1`, `socket-pktinfo`, `fastrand`, `flume`, `if-addrs`, `socket2 0.6.x`, or `mio 1.2.x`.
- **Verified vs. unverified boundaries**: Verified on Linux x64: source-level equivalence of `register` re-announcement, RFC 1035 TXT boundary truncation and Unicode/route-separation/saved-settings regressions, Linux core regression suites, and `--locked` cross-compilation for Linux x64, Windows x64, and macOS ARM64 (default and `--no-default-features`). Unverified: real Android Quick Share peer interoperability and native Windows/macOS mDNS runtime execution; cross-compilation does not establish Windows/macOS runtime acceptance or Android interoperability.


### Verification taxonomy (Stage 3 / Stage 4)

Every platform slice is classified strictly into four separate levels (never conflating cross-compilation with runtime acceptance):

| Level | Meaning |
| --- | --- |
| `IMPLEMENTED` | Source code and tests exist in the repository. |
| `BUILD VERIFIED` | `--locked` compilation / cross-compilation and host-side unit tests pass. |
| `RUNTIME VERIFIED` | Native execution of host, ACL/security, lifecycle, and IPC/storage tests passes on the target OS (e.g., native Windows MSVC CI). |
| `ACCEPTED` | Physical peer interoperability (e.g., Android Quick Share) and installed OS acceptance gates pass. |

Stage 3 Windows NTFS runtime and physical Android peer acceptance gates remain **OPEN**; preparatory Stage 4A host/IPC work does not close Stage 3.

#### Native Windows MSVC CI gate (Slice 4A-2)

The native Windows MSVC CI gate is defined in [Operations](RQUICKSHARE_OPERATIONS.md#native-windows-msvc-ci-gate-stage-3--stage-4a) and implemented by `.github/workflows/windows-host-ci.yml` (`windows-latest`, `x86_64-pc-windows-msvc`, `--locked`).

| Scope | Raised to `RUNTIME VERIFIED` only by a passing native Windows MSVC run |
| --- | --- |
| Stage 3 | NTFS safe-receive and junction/reparse unit tests (`receive::windows::tests`), outgoing held-source tests (`platform::windows_source::tests`), Windows filename validation tests (`given_windows_`), `diagnostics::` tests, and `rquickshare-lan-diag.exe --json --check-lan`. |
| Stage 4A | `windows_host::` tests in default and LAN-only modes (IPC framing, negotiation, correlation, bounded queues, lifecycle, named-pipe DACL/SID/session/single-instance checks) and `rquickshare-win-host.exe --smoke-self-check`. |

Until a native run passes, these items stay at `BUILD VERIFIED` (Windows GNU cross-compilation and Linux host tests). `ACCEPTED` remains **OPEN** for physical Android LAN peer interoperability, C# `System.Text.Json` client interoperability, the WinUI 3 shell and a signed installer. Stage 3 acceptance is not closed by the Stage 4A gate.

#### Native Windows CI defect: local DOS paths classified as network shares

The first native Windows MSVC run of `windows-host-ci.yml` failed in `receive::windows::tests`: 9 of 11 tests panicked at `WindowsRoot::pin(...).unwrap()` with `Unsupported`: "Network shares are not supported for safe receive storage" for local temporary directories. Only the two tests that expect pinning to fail passed.

- **Root cause**: `verify_local_ntfs` in `core_lib/src/receive/windows.rs` calls `GetFinalPathNameByHandleW` with `VOLUME_NAME_DOS`, which returns local paths as `\\?\C:\...`. The check `final_str.starts_with(r"\\?\UNC\") || final_str.starts_with(r"\\")` treats every `\\` prefix, including the local `\\?\` prefix, as a network share. `core_lib/src/platform/windows_source.rs` contains the same check for outgoing held sources.
- **Fix**: a portable classifier `windows_name::local_dos_drive_letter` accepts only `\\?\X:\...` and `X:\...` and returns the drive letter for the existing `GetDriveTypeW` remote-drive check. UNC, device-namespace, volume-GUID and unrecognized forms are rejected. Reparse-point, junction, traversal, ADS and no-overwrite protections are unchanged. Portable unit tests cover the prefix forms on Linux.
- **Verification boundary**: the fix is verified by Linux unit tests of the classifier and Windows GNU cross-compilation only until a native Windows MSVC run passes. Cross-compilation does not establish Windows runtime correctness.

#### Native Windows CI defect: handle-relative publication rename rejected with error 87

The second native Windows MSVC run of `windows-host-ci.yml` (after the local DOS path fix) passed 7 of 11 `receive::windows::tests`. The 4 failures all occur on the first `WindowsPublication::publish` with `Os { code: 87, InvalidInput }` (`ERROR_INVALID_PARAMETER`); the concurrent publication test observed 0 successful publications instead of 1. Later workflow steps, including the Stage 4A host and IPC tests, were skipped.

- **Root cause**: `rename_relative_no_overwrite` called `SetFileInformationByHandle(FileRenameInfo)` with `RootDirectory` set to the pinned parent handle and a relative leaf `FileName`. The Win32 wrapper converts a relative `FileName` into an absolute NT path (via `RtlDosPathNameToNtPathName_U_WithStatus`) and passes the non-null `RootDirectory` through unchanged. `NtSetInformationFile` rejects a non-null `RootDirectory` combined with an absolute name with `STATUS_INVALID_PARAMETER`, which surfaces as error 87. Evidence: source inspection of the publication path, and an independent Microsoft Q&A debugging analysis that captured the converted absolute name passed to `NtSetInformationFile` and showed the same handles and relative name succeeding through direct `NtSetInformationFile(FileRenameInformation)`. The buffer layout, `FileNameLength` in bytes and `DELETE` access on the staging handle match the documented requirements. Whether the armed delete-on-close disposition affects the rename is not separately established; the observed failure is explained by the wrapper conversion.
- **Fix**: call `NtSetInformationFile` with `FileRenameInformation` directly, keeping the pinned parent `RootDirectory`, the relative leaf name and `ReplaceIfExists = false`. The buffer is sized from `offset_of!(FileName)` plus the name bytes. Failures are mapped through `RtlNtStatusToDosError` so callers still receive Win32 error codes. Publication stays handle-anchored, no-overwrite and without absolute-path fallback.
- **Verification boundary**: native Windows runtime confirmation requires a passing native Windows MSVC run; Linux tests and Windows GNU cross-compilation do not establish it.

#### Native Windows CI defect: publication rename rejected with access denied while delete-on-close is armed

The native Windows MSVC run of `windows-host-ci.yml` after the handle-relative NT rename fix again passed 7 of 11 `receive::windows::tests`. Error 87 no longer occurred. The same 4 tests failed on the first `WindowsPublication::publish` with `Os { code: 5 }` (`ERROR_ACCESS_DENIED`); the concurrent publication test observed 0 successful publications instead of 1. Later workflow steps, including the Stage 4A host and IPC tests, were skipped.

- **Root cause**: staging is armed with delete-on-close before publication, and delete-on-close was cleared only after a successful rename. MS-FSA FileDispositionInformation sets `Open.Link.IsDeleted` to `TRUE` when delete is pending, and MS-FSA FileRenameInformation fails with `STATUS_ACCESS_DENIED` when `Open.Link.IsDeleted` is `TRUE`. The rename therefore failed while the staging link was marked deleted.
- **Approved fix (Option A)**: `publish` clears delete-on-close immediately before `NtSetInformationFile(FileRenameInformation)` and immediately re-arms delete-on-close if the rename fails, then returns the rename error. The redundant clear after a successful rename is removed. Handle anchoring, no-overwrite (`ReplaceIfExists = false`), reparse rejection and tests are unchanged.
- **Crash window**: cancellation, drop, rename or publish errors, and a process crash during transfer still auto-delete staging. The only narrow exception is a hard process crash strictly between clearing delete-on-close and completing the rename syscall, which may leave a hidden `.rqs-stage-*.tmp` file.
- **Verification boundary**: native Windows runtime confirmation requires a passing native Windows MSVC run; Linux tests and Windows GNU cross-compilation do not establish it.

## Validation state

Stages 1–10 have no acceptance evidence for this rollout. The shared library typechecks with default and LAN-only features for Linux x64, Windows x64 and macOS ARM64; internal Stage 2 capability, outgoing/incoming held-authority storage, settings and service-owner contracts are wired into the existing Linux runtime, received-file and settings adapters with Linux parity unit tests; and Stage 3 adds the Windows `NtCreateFile`/`RootDirectory` local-NTFS safe receive and outgoing held-source storage backends, portable Windows filename validation and the `rquickshare-lan-diag` diagnostic binary. Verified on Linux x64: Linux unit/integration regressions, portable Windows filename validation, diagnostic report output (capabilities, receive-root pinning, held send-source acquisition, and count-only LAN readiness), and `x86_64-pc-windows-gnu` locked cross-compilation of the library, `rquickshare-lan-diag` binary and full unit-test target (including non-admin NTFS junction, TOCTOU, concurrent publication, cancellation cleanup and overwrite-rejection tests) in both default and LAN-only modes. Unverified: native Windows NTFS runtime execution of the Windows backend tests, physical Windows LAN peer exchange, non-NTFS volumes, and SMB/UNC shares; cross-compilation does not establish Windows runtime correctness or a support-matrix change. Linux defaults are unchanged. No new platform or protocol is supported by this plan. Track the current gate and remaining risks here when evidence changes. Broader Mode B coverage and upstream maintenance limitations remain open. Prior 1.0.1 stable checks and owner-reported installed smoke acceptance do not establish later release readiness. Keep the residual coverage audit separate from release acceptance. See [Testing](RQUICKSHARE_TESTING.md) and the [Release Contract](RELEASE_CONTRACT.md).
