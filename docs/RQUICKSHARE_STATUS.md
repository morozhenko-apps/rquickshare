# rQuickShare status

## Published and candidate versions

The native Linux release baseline is `native/v1.0.3`. Platform rollout proceeds in development with Linux regression gates. Additional distribution and future releases require their own acceptance and publication approval. [Release notes](https://github.com/morozhenko-apps/rquickshare/releases) own published changes. [Open issues](https://github.com/morozhenko-apps/rquickshare/issues?q=is%3Aissue+is%3Aopen) own the actionable backlog.

## Known limitations

- [#72: Running processes during package upgrades](https://github.com/morozhenko-apps/rquickshare/issues/72) requires installed migration and replacement evidence. Source changes alone do not close this gate.
- [#8: Bluetooth-to-Wi-Fi transfer upgrade](https://github.com/morozhenko-apps/rquickshare/issues/8) remains subject to session admission and intended-peer verification.
- [#16: Verified device grouping](https://github.com/morozhenko-apps/rquickshare/issues/16) requires authenticated route equivalence. Keep unverified routes separate.

## Fedora qualification

[#103](https://github.com/morozhenko-apps/rquickshare/issues/103) tracks remaining Fedora 45 x86_64 KDE Wayland qualification separately from the accepted DEB evidence and Windows/macOS portability. The native Fedora package candidate passed the source RPM and binary RPM byte/identity checks, clean installation, reinstallation, removal and offline loader verification. The exact candidate also passed an isolated real Fedora 45 Plasma Wayland session: Layer Shell, KDE StatusNotifierWatcher, D-Bus activation of both installed systemd user services, registered tray item, cold activation, Dolphin service-menu metadata and the actual Bubblewrap/Glycin preview decoder (valid and rejected input). The VM was removed after verification. The released 1.0.3 RPM is publicly available, including through Fedora COPR, and its signed native package transaction has been verified. Physical peer transfer, actual Dolphin send interaction, upgrade to a distinct RPM release and bundled dependency licensing review remain separate gates. Full platform support remains Ubuntu-only until those required checks pass.

## Platform rollout

Stages 1–3 are under integration following the 1.0.3 release baseline. Advance one stage at a time with a scoped change, the [architecture boundaries](RQUICKSHARE_ARCHITECTURE.md#portable-service-design), [acceptance matrix](RQUICKSHARE_TESTING.md#platform-rollout-acceptance) and [delivery rules](RQUICKSHARE_OPERATIONS.md#platform-delivery-after-linux-stabilization). Stages describe dependencies, not release dates or authorization to publish.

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

This supplement preserves the original stage order, scope and exit gates. The [asulwer fork](https://github.com/asulwer/rquickshare) is a design and test reference, not a replacement architecture or a source for direct code imports. Its documented capabilities and source modules are not independent acceptance evidence.

| Applicable stage | Additional evaluation |
| --- | --- |
| 1 | Compare maintained mDNS implementations; evaluate dual-stack discovery and a shared Cargo workspace without changing Linux defaults. Review dependency updates individually, not as a blanket upgrade. |
| 3 and 5 | Test LAN discovery with Android peers that temporarily lose their shared Wi-Fi connection when opening the sharing sheet; distinguish unavailable routes from empty discovery. |
| 6 | Evaluate Finder Share Extension integration, explicit file selection and held source authority. |
| 8 | Compare BLE advertising, GATT, MTU negotiation, Linux L2CAP, QR discovery, Windows hotspot and Wi-Fi Direct. Investigate transport feasibility before committing to adapter interfaces, without advancing implementation ahead of existing gates. Preserve authenticated peer binding, cancellation and LAN fallback eligibility. |
| Linux distribution and build maintenance | Keep native distribution; Snap and Flathub/Flatpak are excluded from the current product scope to preserve full desktop integration, service ownership and transfer behavior. Evaluate Thin LTO separately from platform acceptance. |

Use the reference project's [known limitations](https://github.com/asulwer/rquickshare/blob/HEAD/KNOWN_ISSUES.md) to derive regression cases for radio coexistence, first-connection failure, out-of-order protocol messages and interrupted discovery. Verify observations independently. No AirDrop implementation is established by this reference.

### mDNS and portability integration

The portable core uses the published `mdns-sd 0.23.1` dependency with IPv4-only discovery and advertisement. Preserve the existing device-name settings limit and truncate only the wire TXT encoding on UTF-8 boundaries. Re-register the current service to refresh announcements. Verify Linux parity, native target builds, dependency advisories and regenerated Fedora license evidence before acceptance. Dual-stack and workspace changes remain separate evaluations.

### Windows LAN readiness

The Windows NTFS backend uses held receive and send authority. The diagnostic peer client exercises actual core discovery, session-owned outbound dispatch and explicit incoming consent. The Windows desktop IPC controller remains an evaluation prototype. Its simulated transfers do not establish native UI or peer acceptance.

| Gate | Current evidence |
| --- | --- |
| Portable core and Linux contracts | Locked Linux/core, diagnostic consent and native GTK regression checks passed on [PR #120](https://github.com/morozhenko-apps/rquickshare/pull/120). |
| Windows storage and evaluation IPC | Native MSVC checks passed on PR #120, including NTFS publication, abrupt process exit, held outgoing source and host/IPC evaluation. |
| Physical LAN | Windows ↔ Android and Windows ↔ Linux transfers, interruption and consent remain untested. |
| Fedora packaging | Locked dependency notices were regenerated and checked on PR #119; subsequent RPM candidates require package verification. |
| Windows desktop | Production IPC binding, lifecycle and C# interoperability remain open. |

The initial storage scope is local NTFS. Network shares and other filesystems are unsupported. Native Windows regression checks verified staging cleanup on process exit before and after the link-based publication transition. Existing orphan staging files from earlier implementations are not automatically deleted. Physical LAN peer acceptance remains untested. See [Testing](RQUICKSHARE_TESTING.md) and [the Release Contract](RELEASE_CONTRACT.md). No support-matrix or release authorization follows from portability source changes.
