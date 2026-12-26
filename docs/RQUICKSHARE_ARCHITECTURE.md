# rQuickShare architecture

## Component boundaries

| Component | Responsibility |
| --- | --- |
| `core_lib` | Nearby discovery, protocol and transport, sharing sessions, payload handling and native service contracts. |
| `native_desktop` | GTK4/Layer Shell tray and desktop presentation, consent and transfer controls, settings and desktop integration. |
| `app/main`, `app/main/src-tauri` | Retained Vue/Tauri frontend and legacy desktop integration; maintenance does not add supported platforms. |
| `native_desktop/packaging`, `scripts` | Native Debian package, distribution contracts and verification tools. |

The Linux native daemon owns sharing state, transfer lifetime and transactional settings. GUI clients use the user-session service; they do not start a competing transport owner or become a second persistent settings writer. Build and synthetic UI preview must not install or activate production services.

Explicit native activation checks whether the fixed service name is advertised by the session broker, independently of optional broker feature flags. The packaged service delegates startup to its systemd user unit and has no executable fallback that starts the application. Activation must retain broker reply validation, same-user and stable-owner checks, cancellation and passive client readiness checks. Activation does not grant process ownership to the caller.

## Identity, consent and session ownership

Treat peer advertisements, labels, endpoint addresses, payloads and transport input as untrusted. Device/route equivalence requires authenticated, session-bound evidence. Keep independent routes when proof is unavailable; names, addresses and advertisements are not trust authorities. Explicit incoming consent, decline and cancellation precedence, session ownership and bounded lifetimes must hold across discovery, route changes and desktop actions. UI state cannot manufacture protocol success. No implicit recipient change or automatic trust expansion. Select one eligible authenticated route automatically when verified equivalence is established; missing or conflicting evidence keeps separate entries. Do not introduce manual transport pickers, duplicate sends or silent retries after peer contact or consent. Account-linked recognition requires an authorized identity provider and independently verified route binding; anonymous sharing must remain available.

## Content and storage

Validate incoming metadata, bounds and content before publishing ordinary completed files. Pin destination authority to the admitted request; later settings changes apply to later requests. Keep filesystem operations within the intended destination and prevent unintended overwrite or unrelated-file disclosure. Publish completed file content only; discard unpublished partial content on failure, preserve already completed members and represent partial outcomes explicitly. Unsupported safe-publication capabilities must fail rather than silently fall back to ordinary partial files. Native outgoing input uses bounded, held read-only resource authority; do not reopen untrusted names or silently substitute another source.

Prepared outgoing sources and admitted work have independent lifetimes. Multiple recipients have independent outcomes. A chosen clipboard format must not silently fall back after failure. File reveal and clipboard actions require the appropriate validated ownership; received text and links are not executed.

## Desktop, configuration and failure boundaries

Discovery, network transport, persistent settings, filesystem access and UI presentation are distinct failure domains. Maintain bounded resources, predictable interruption/shutdown and explicit error reporting. Settings changes require an authoritative acknowledgement; corrupt or unreadable settings must not silently reset. Login startup is opt-in. Hiding the card or disabling future login startup does not terminate active transfers. Respect session privacy and notification policy.

Preserve public interfaces, stored data compatibility and the agreed product invariants. Material changes to identity, authorization, protocol or persistent contracts require explicit architectural approval. See [Testing](RQUICKSHARE_TESTING.md) and [AGENTS.md](../AGENTS.md).


## Portable service design

Keep one repository and one Rust application service. Introduce internal boundaries in place, starting with the existing Linux implementation. Move files or extract crates only when a second implementation needs the separation. Keep the existing Linux daemon and D-Bus contract, GTK presentation, package identity and legacy frontend intact.

| Boundary | Responsibility |
| --- | --- |
| Application | One owner per user session serializes commands, settings and consent. Clients read snapshots and bounded events. Reconnect from an authoritative snapshot after event loss. |
| Protocol | Quick Share owns wire compatibility, peer evidence and protocol results. Add a separate protocol only after interoperability review. |
| Discovery and transport | Providers report candidate routes and establish connections. Start with mDNS and TCP. Keep Bluetooth, Wi-Fi upgrades and any future AWDL support independently optional. |
| Storage | Hold outgoing read authority and the admitted destination. Stage incoming content, validate, publish without replacement and return receipts for completed members. |
| Platform | Adapt storage primitives, settings persistence, IPC, notifications, clipboard, file reveal, permissions and lifecycle. UI renders state and submits user intent. |

Positioned file reads and writes go through shared helpers. Unix, including the Linux default, uses `FileExt` and does not move the file cursor. Windows uses the standard positioned calls. Linux-only services, safe directory authority and the D-Bus daemon stay behind `target_os = "linux"`.

### Stage 1 mDNS dependency boundary

LAN advertisement and discovery use `mdns-sd` from the `Martichou/mdns-sd` `unsolicited` branch at `c3d6ec2e`. Relative to upstream `0.10.4`, that fork adds public `ServiceDaemon::register_resend` and family-selective `ServiceInfo::enable_addr_auto(AddrType)`. rquickshare calls `register_resend` to rebroadcast a visible service and selects `AddrType::V4`.

Keep this dependency until a replacement preserves forced re-announcement, keeps IPv4-only automatic addresses unless dual-stack is separately approved, and passes Linux parity plus locked builds for Linux, Windows and macOS. Upstream `mdns-sd 0.23.1` has no public `register_resend` and a different `enable_addr_auto()` signature. `zeroconf` documents that Bonjour must be installed on Windows. The comparison and decision criteria are recorded in [status](RQUICKSHARE_STATUS.md#mdns-dependency-evaluation). This boundary does not change the dependency, dual-stack behavior, or repository layout.

Internal Stage 2 contracts under `core_lib/src/platform` resolve five-axis capabilities and define portable boundaries for held outgoing source authority, held receive destination authority, single-writer settings persistence and single-owner service commands/events behind the existing Linux adapters; the Linux settings worker, received-file opener and native runtime consume these internal contracts directly without changing Linux defaults or D-Bus behavior.

### Windows safe receive storage (Stage 3)

On Windows, held receive destination authority is implemented behind the same `ReceiveDestinationContract` using direct `windows-sys` 0.61.2 bindings isolated inside a dedicated `#[cfg(windows)]` module with RAII handle ownership (`OwnedHandle`) and documented `SAFETY` invariants:

- **Handle-anchored traversal (`NtCreateFile` + `RootDirectory`)**: Pinning a receive root opens the directory with `FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT`, rejects `FILE_ATTRIBUTE_REPARSE_POINT`, and verifies a local NTFS volume (`GetFileType == FILE_TYPE_DISK`, `GetVolumeInformationByHandleW` filesystem `NTFS`, and rejecting UNC / remote drives). Subdirectory traversal and member opening resolve one validated component at a time via `NtCreateFile` relative to the held `RootDirectory` handle with `FILE_OPEN_REPARSE_POINT`, rejecting `FILE_ATTRIBUTE_REPARSE_POINT` at every step to eliminate TOCTOU, untrusted string path re-resolution, and intermediate symlink/junction traversal.
- **Staging and atomic no-overwrite publication**: Incoming files are staged in the pinned parent directory with `DELETE | FILE_WRITE_DATA | FILE_READ_ATTRIBUTES` and exclusive sharing, then immediately marked delete-on-close (`FileDispositionInfo { DeleteFile: true }`) so cancellation, drop, or process crash removes unpublished partial files automatically. Atomic publication verifies size, flushes data, executes `SetFileInformationByHandle(FileRenameInfo)` with `RootDirectory` set to the pinned parent handle and `ReplaceIfExists = false`, and only after rename succeeds disarms delete-on-close (`FileDispositionInfo { DeleteFile: false }`) before closing the handle so a published file is never deleted. Unsupported filesystems or network shares fail closed without fallback.
- **Windows filename validation**: Portable validation rejects reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, including with extensions or trailing dots/spaces), Alternate Data Streams (`:`), traversal (`.`, `..`, `/`, `\`), UNC/device/drive prefixes, control and forbidden characters, trailing dots/spaces, components exceeding 255 UTF-16 code units, and case-insensitive name collisions within a batch.
- **Held outgoing source authority (`SendSourceFileContract` / `SendSelectionContract`)**: Windows outgoing file and directory selection is implemented in a dedicated `#[cfg(windows)]` module with RAII `OwnedHandle`/`File` ownership. Roots are opened with `CreateFileW(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)`, rejecting `FILE_ATTRIBUTE_REPARSE_POINT` and verifying local NTFS. Directory trees are enumerated directly from held directory handles via `GetFileInformationByHandleEx(FileFullDirectoryInfo)` and each child is opened one validated component at a time via `NtCreateFile` anchored to `RootDirectory` with `FILE_OPEN_REPARSE_POINT`, enforcing selection budgets, Windows filename rules, and case-insensitive collision rejection. Positioned reads use `FileExt::seek_read` through the shared bounded chunk reader without reopening names or moving the file cursor.
- **Scope and diagnostic host**: Initial Stage 3 acceptance is limited to local NTFS without administrator privileges; non-NTFS volumes and SMB/UNC shares remain unsupported. `rquickshare-lan-diag` is a permanent dev/QA diagnostic binary calling production `core_lib` directly with human-readable and `--json` output for capability checks, receive-root pinning (`--check-receive-dir`), held outgoing source acquisition (`--check-send-source`), and non-privileged LAN readiness (`--check-lan`: ephemeral loopback TCP bind plus count-only non-loopback IPv4/IPv6 interface totals without exposing raw local IP addresses or hostnames), returning a non-zero exit code when any requested check fails.

A discovery observation identifies a route, not a trusted device. Bind each session to its selected peer evidence, route, payload and recipient outcome. Verify equivalence before grouping routes or changing transport. Reject stale commands after cancellation, owner replacement or session expiry. Preserve the existing identity and consent rules above.

Resolve each capability from build support, OS support, hardware, permission and current availability. Report unavailable reasons separately. Losing Bluetooth must leave eligible LAN operations usable. Losing safe storage must prevent admission of affected files. A canonical path alone cannot stand in for held source or destination authority.

### Native boundaries

Evaluate WinUI 3 with C# and a per-user Rust host over named pipes on Windows. Evaluate SwiftUI with AppKit and either an in-process Rust bridge or XPC on macOS. Prefer the smallest boundary that preserves transfer lifetime and single ownership. Before fixing an interface, demonstrate caller authorization where applicable, bounded messages, version compatibility, cancellation, restart and safe shutdown. Keep transport and persistent writes out of presentation code.

For system AirDrop, use [AppKit sharing services](https://developer.apple.com/documentation/appkit/nssharingservice/name/sendviaairdrop) only after an explicit user action. Check item eligibility and preserve source authority through handoff. Keep system selection separate from Quick Share routes. Distinguish cancellation, failure, handoff and confirmed completion. Never infer delivery from opening a picker or silently fall back to another protocol.

Use external projects for design comparison and test ideas only. Implement changes independently and preserve existing upstream attribution.
