# rQuickShare status

## Published and candidate versions

The latest verified native Linux tag is `native/v1.0.2`. The current priority is the Linux 1.0.3 upgrade and release. [Release notes](https://github.com/morozhenko-apps/rquickshare/releases) own published changes. [Open issues](https://github.com/morozhenko-apps/rquickshare/issues?q=is%3Aissue+is%3Aopen) own the actionable backlog.

## Known limitations

- [#72: Running processes during package upgrades](https://github.com/morozhenko-apps/rquickshare/issues/72) requires installed migration and replacement evidence. Source changes alone do not close this gate.
- [#8: Bluetooth-to-Wi-Fi transfer upgrade](https://github.com/morozhenko-apps/rquickshare/issues/8) remains subject to session admission and intended-peer verification.
- [#16: Verified device grouping](https://github.com/morozhenko-apps/rquickshare/issues/16) requires authenticated route equivalence. Keep unverified routes separate.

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

## Validation state

Stages 1–10 have no acceptance evidence for this rollout. No new platform or protocol is supported by this plan. Track the current gate and remaining risks here when evidence changes. Broader Mode B coverage and upstream maintenance limitations remain open. Prior 1.0.1 stable checks and owner-reported installed smoke acceptance do not establish later release readiness. Keep the residual coverage audit separate from release acceptance. See [Testing](RQUICKSHARE_TESTING.md) and the [Release Contract](RELEASE_CONTRACT.md).
