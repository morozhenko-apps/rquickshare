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
