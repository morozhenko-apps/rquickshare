# rQuickShare testing

## Evidence and execution

Source tests, installed native/device acceptance, signed distribution and public artifact verification are separate evidence classes. Passing one does not prove the others. Record PASS, FAIL or UNTESTED for the exact applicable scope; distinguish known flaky checks and owner-reported physical results from executed automation.

Normal Preflight includes format/contracts, frontend, core and desktop Rust checks. Native GTK verification is a separate applicable gate. Run the entire applicable ordinary test suite once at final validation, including enumerated race-sensitive probes. Run selected ten-repetition probes only during a separately requested periodic Mode B audit. Diagnose failures before bounded targeted reruns; never retry to green, weaken assertions or hide new instability. PR scope must consider both sides of renames/deletions and all live fixture or packaged inputs. An absent, failed or inconsistent required result is not success.

Use [BUILD.md](../BUILD.md) and component build guides for local commands. The workflows and scripts under `scripts/tests` own current commands and validation contracts.

## Periodic Mode B

Mode B is an explicitly selected engineering coverage audit for a substantial accumulated scope, not a recurring CI job, tag step or automatic release prerequisite. Follow the agent contract: repository scan, risk/invariant analysis, exhaustive artifact inventory, branch map, Positive/N1–N12 matrix, interaction matrix, estimation, per-file coverage map, implementation, mutation review, stable/flaky execution and completion gate. An incomplete inventory or missing scenario is not complete coverage. Preserve deterministic negative and boundary tests, real subject-under-test behavior and contract-based dependency fakes. Maintain the detailed historical scenario inventory in controlled engineering records until it is reconciled against the current source. Historical results cannot establish current coverage. The residual Mode B audit follows publication of 1.0.1; ordinary release gates remain mandatory.

## Risk-based scenario inventory

Reconcile every independent applicable case with the current source and existing tests before implementation. This domain map is a starting point, not an exhaustive branch matrix or a coverage claim.

| Domain | Required scenario families |
| --- | --- |
| Discovery and routing | Advertisement and metadata parsing, endpoint lifetime and replacement, availability and address selection, radio lifecycle, stale or conflicting route evidence, shutdown and cancellation. |
| Protocol and transport | Framing and payload limits, incomplete input, timeout, EOF, interruption, concurrent session ownership, transport migration, cancellation and terminal outcomes. |
| Consent and transfers | Explicit admission and rejection, one intended recipient, ordinary text/file/folder and multi-file content, zero-length/final-chunk boundaries, metadata continuity, explicit retry, partial success and independent recipients. |
| Filesystem and resources | Source and destination ownership, bounded preparation, storage failures, conflicting files, transaction rollback, cancellation, lifecycle and resource release. |
| Native desktop | IPC/portal validation, connection changes, clipboard ownership and asynchronous completion, settings acknowledgements, visibility, notification privacy, row/card state, reveal and monitor placement. |
| Presentation and package | Locale and formatting boundaries, safe untrusted labels, preview/sandbox and subprocess lifecycle, desktop integration assets, package lifecycle and signed distribution. |
| Retained components | Legacy frontend/Tauri, source/build/packaging/CI scripts and independent real-device acceptance. |

For every key flow evaluate Positive and N1–N12: input validation; bounds and limits; network failure; retry/idempotency; concurrency; corrupt/stale data; permissions/security; locale/time; interruption/UI; privacy; entitlements; storage failure. Record covered, planned or not applicable with rationale for every cell; hardware-only is untested until demonstrated. Enumerate actual branches and meaningful interactions, estimate required tests, map production files, implement all planned cases, review assertion mutations and record exact stable/flaky outcomes. Complete Mode B only when public methods, branches, business rules, invariants, boundary values, applicable negative cases and interactions are all covered. Report results per component and instrumentation denominator, not a combined average.

## Installed native/peer checks

Use the exact candidate and actual supported desktop/peer versions. Preserve content hashes locally without publishing private paths, identifiers, contents or verification codes.

| Area | Expected observation |
| --- | --- |
| Discovery and consent | Both directions reach the intended device; verification belongs to the actual request; rejection leaves no received content. |
| Ordinary content | File, multi-file, folder and text/link transfers preserve bytes and hierarchy; existing files remain intact; copy/open is explicit. |
| Interruption and retry | Cancel and interrupt large transfers; no ordinary incomplete file or false success; completed members and partial outcome remain accurate. |
| Recipients and UI | Independent recipient outcomes; accurate progress and cancellation; admitted work survives card hiding; lock and notification privacy hold. |
| Desktop lifecycle | File-manager send, opt-in login startup, launcher/tray and controlled quit/restart preserve one service owner. |
| Package lifecycle | Install, upgrade and removal for the supported platform resolve dependencies and preserve supported settings recovery. |

Unavailable peers/platforms remain untested. Stop on concrete failure and diagnose the root cause. A preview or package build is not installed acceptance. The installed-upgrade runner must first prove a real, non-lingering login session, the session user manager and systemd activation on its user D-Bus. A credential-free synthetic login on a disposable hosted VM tests this capability without installing the application; it is not evidence that an installed upgrade or physical transfer succeeds. The separately dispatched installed-migration gate accepts only a successful native package smoke artifact from an ancestor of the current development source with unchanged product inputs, its independently observed package digest, and the authenticated 1.0.2-1 baseline digest. It installs the two exact packages sequentially on a disposable Ubuntu VM, in an actual non-lingering login with KWin Wayland’s virtual output and the real KDE StatusNotifierWatcher. Verify the advertised Layer Shell protocol and the same-user watcher before activating either worker; X11 and missing tray providers cannot establish acceptance. Start the real installed KDED process under the synthetic graphical login (as a desktop-session prerequisite), require its D-Bus service and watcher to belong to that process, and stop it during owned-session teardown. D-Bus activation of KDED itself is a separate diagnostic: supervised startup established the real watcher while broker activation failed during Qt initialization. Do not start either application worker directly; both still require genuine D-Bus/systemd activation. KDED publishes its bus name before exporting its control object: wait for the real `loadedModules` reply under a bounded readiness condition, then require successful module load, ownership and protocol-property checks. Report the exact failed watcher prerequisite without exposing raw desktop logs. When either installed worker fails during activation, record only fixed environment-contract indicators (runtime directory owner/mode, user manager runtime, bus and display variables) and classify its own current-boot journal under the synthetic UID and exact user-unit name. The root-owned hosted fixture can read these scoped entries even when the disposable user has no journal access; emit only allowlisted baseline startup error categories and distinguish unavailable/unclassified journal evidence. Do not change product settings or activation conditions to make a diagnostic pass. The manual watcher-only capability probe uses the same hosted OS, synthetic login, KDE dependencies, virtual compositor and activation environment but installs neither product package. It invokes the same D-Bus activation operation with a client that preserves named D-Bus errors, reports only allowlisted error classes and Qt display/plugin failure indicators, and emits a failure receipt promptly. On success it confirms the control interface, watcher module, same-user owner and protocol property; it never exposes raw D-Bus or desktop output. A distinct supervised-start diagnostic can launch the real KDED directly in the synthetic Wayland login, verify the bus owner PID belongs to that owned process, and classify client plugin/linkage failures. On Ubuntu 26.04, inspect the Wayland platform plugin in the installed `libqt6waylandclient6` package (Qt 6.10), rather than assuming it is shipped by `qt6-wayland`; distinguish a missing plugin, unresolved link dependency, loader rejection and display initialization failure. This distinguishes D-Bus launch environment from Qt initialization without substituting a watcher or bypassing application activation. Terminate the disposable login and wait for its process ownership to reach zero before removing the synthetic account; a successful watcher receipt cannot override a teardown failure. A successful probe is not an installed-upgrade result. Verify both active package-owned workers and their D-Bus ownership before and after the migration, the configured readiness receipt, unchanged login enablement, and a cold D-Bus activation after stopping both workers. The virtual display does not establish physical desktop/tray or peer acceptance. Subsequent-version idle and busy replacement require a distinct package generation and separate evidence.

## Native localization

The native UI defines 20 canonical locale IDs in its source catalog. Preserve English fallback, correct placeholders and pluralization, language-specific direction and formatting, and display-only isolation of untrusted labels. Never translate action IDs or change consent, protocol, stored data or settings semantics to improve presentation. Validate catalog coverage, key uniqueness, nonempty translations, dynamic count and byte boundaries, and desktop entry integrity with the existing source and package tests. Review the entire locale catalog through agent-led contextual analysis and automated semantic/invariant checks. The owner is not required to manually traverse all 20 locales; representative installed language switching, persistence, layout, font rendering, RTL and consent checks remain separate evidence. Structural tests are not native-speaker signoff.

## Signed distribution

Test wrong keys, signatures, indexes, package hashes, malformed metadata, conflicts, interrupted publication, immutable same-byte reuse and failed readback. Verify the approved exact source and native package identity, complete public artifact bytes and isolated signed APT acquisition. A missing or mismatching authority blocks publication. Do not use production credentials or modify host trust during offline tests.


## Platform rollout acceptance

Apply existing stable gates and [evidence rules](#evidence-and-execution) at each relevant milestone. Preserve Linux regression coverage throughout. Run the same service and storage contracts against each real adapter. Record results per OS, build, direction and payload. Mark unavailable hardware UNTESTED. Do not infer native acceptance from a simulator, loopback or a successful build.

| Stage | Required evidence |
| --- | --- |
| Portable core | Locked library build on all initial targets, existing Linux defaults, LAN-only configuration without optional radios, protocol and session regressions |
| Service and storage | One writer, stale command rejection, reconnect, failed settings write, inaccessible destination, source replacement, links and reparse points, name collisions, interrupted writes, disk full and partial batches |
| Windows LAN | Windows ↔ Android and Windows ↔ Linux on physical endpoints |
| macOS LAN | macOS ↔ Android, macOS ↔ Linux and macOS ↔ Windows on physical endpoints |
| Native shell | Installed startup hidden, second launch, panel dismissal during transfer, denied notifications, clipboard and reveal ownership, opt-in login, sleep, restart, upgrade and removal |
| System AirDrop | Real Mac to iPhone, iPad and Mac. Check unsupported items, unavailable service, picker cancellation, failure and reported result against observed receipt. |
| Advanced connectivity | Test each route independently, radio loss, conflicting identity evidence, duplicate observations, transition failure, cancellation during upgrade and absence of duplicate sends. |

For every LAN pair send text and files both ways. Compare exact content, including an empty file and a multi-chunk file. Exercise decline, cancellation, timeout, network loss and explicit retry. Check private-network firewall denial on Windows and local-network denial on macOS. Verify no partial publication, no overwrite, no execution of links and no false success. Repeat the matrix from installed clients before claiming support.

For independent AirDrop research, record supported hardware classes, required privileges, normal Wi-Fi coexistence, repeatable discovery and controlled peer exchanges. Stop at feasibility if safe consent, identity, bounded access or reliable transport cannot be demonstrated.
