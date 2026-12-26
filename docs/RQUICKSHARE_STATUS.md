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


## Validation state

Stages 1–10 have no acceptance evidence for this rollout. The shared library typechecks with default and LAN-only features for Linux x64, Windows x64 and macOS ARM64; internal Stage 2 capability, outgoing/incoming held-authority storage, settings and service-owner contracts are wired into the existing Linux runtime, received-file and settings adapters with Linux parity unit tests; and Stage 3 adds the Windows `NtCreateFile`/`RootDirectory` local-NTFS safe receive and outgoing held-source storage backends, portable Windows filename validation and the `rquickshare-lan-diag` diagnostic binary. Verified on Linux x64: Linux unit/integration regressions, portable Windows filename validation, diagnostic report output (capabilities, receive-root pinning, held send-source acquisition, and count-only LAN readiness), and `x86_64-pc-windows-gnu` locked cross-compilation of the library, `rquickshare-lan-diag` binary and full unit-test target (including non-admin NTFS junction, TOCTOU, concurrent publication, cancellation cleanup and overwrite-rejection tests) in both default and LAN-only modes. Unverified: native Windows NTFS runtime execution of the Windows backend tests, physical Windows LAN peer exchange, non-NTFS volumes, and SMB/UNC shares; cross-compilation does not establish Windows runtime correctness or a support-matrix change. Linux defaults are unchanged. No new platform or protocol is supported by this plan. Track the current gate and remaining risks here when evidence changes. Broader Mode B coverage and upstream maintenance limitations remain open. Prior 1.0.1 stable checks and owner-reported installed smoke acceptance do not establish later release readiness. Keep the residual coverage audit separate from release acceptance. See [Testing](RQUICKSHARE_TESTING.md) and the [Release Contract](RELEASE_CONTRACT.md).
