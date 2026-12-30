# rQuickShare product

## Purpose and supported scope

rQuickShare is an independently maintained nearby-sharing client based on [Martichou/rquickshare](https://github.com/Martichou/rquickshare), distributed under GPL-3.0 with upstream attribution. Preserve one product identity and avoid replacing unrelated upstream packages.

The established supported native platform is Ubuntu 26.04 amd64 with KDE Plasma Wayland and Layer Shell. A Fedora 45 x86_64 RPM is also published, with signed installation, reinstallation, removal and isolated KDE Wayland desktop integration verified; full peer-transfer and distinct future RPM-upgrade acceptance remain pending. Android Quick Share devices are sharing peers, not an additional rQuickShare platform. Other distributions, X11, standard GNOME, Windows and macOS are not supported releases. The preview mode is a UI fixture, not a transfer client.

## User-facing behavior

- Discover compatible nearby peers and choose the intended recipient for files, folders, images or text.
- Start with reception hidden, regardless of the previous live visibility choice; outbound discovery remains independent. Enable reception only through an explicit runtime action.
- Present incoming requests with explicit consent and verification information tied to the actual peer and transfer. Unknown peers require appropriate consent.
- Keep the tray card compact and offer a separate view for ongoing and completed transfers. Hiding the card does not cancel admitted work.
- Expose accurate transfer status, cancellation, received-file location and explicit text copy. Do not open received links or overwrite existing files automatically.
- Use supported nearby and local-network connections without uploading file contents to a developer-operated cloud-storage service. Discovery and connection still require information exchange.

Compatibility depends on peer implementation, permissions and available connections. Preserve independent unverified routes; a visible name or address does not establish identity. Never report full success for interrupted or partial content.

## Future directions

The [rollout plan](RQUICKSHARE_STATUS.md#platform-rollout) starts after the current Linux release. These targets do not change supported downloads.

| Target | First usable scope | Deferred |
| --- | --- | --- |
| Windows 11 x64 | Native tray client, Android Quick Share over a shared LAN | ARM64, Bluetooth and hotspot operation |
| macOS on Apple silicon | Native menu bar client, Android Quick Share over a shared LAN | Intel builds, Bluetooth and system AirDrop until separately accepted |
| macOS system AirDrop | Explicit outbound action with the system recipient picker | In-app AirDrop discovery and inbound control are outside this scope |
| Linux and Windows AirDrop | Separate feasibility studies, Linux first | Product support depends on hardware, permissions and peer evidence |

Start with one file and text in both directions. The desktop milestone adds file selection, drag and drop, consent, cancellation, progress, speed and estimated time when measurable, notifications, settings, opt-in login startup and file reveal. Keep active and recently completed transfers available when the panel closes. Show the shared-network requirement and distinguish denied access from an empty device list. Do not promise folders, clipboard formats or multi-recipient support on a new platform until tested there.

Broader Linux session support and optional authorized account-based recognition remain separate future directions. Anonymous sharing remains available without sign-in. Keep distinct protocol identities separate.

Persistent transfer history, protocol-level resume, peer preview expansion and additional payload types are deferred; explicit retry and ordinary sharing safety remain the priority. Existing bounded protocol input handling is retained.

Current limitations and work ownership are in [Status](RQUICKSHARE_STATUS.md). User-facing installation, feedback and privacy policy links are in the [project README](../README.md).

## rQuickShare Native display name

Use **rQuickShare Native** in the launcher, tray, settings, Dolphin actions, package description and future release titles. Attribute the original rQuickShare by Martichou in the README. Keep package, executable, desktop and D-Bus identifiers, APT metadata identity and tag format stable. Historical verification admits only the exact published bytes of renamed assets for DEB versions 1.0.0-1 and 1.0.1-1. New packages must match the source assets. Display changes can be reverted independently of package identity.

The rQuickShare Native mark is maintained in `native_desktop/assets/icons`. Use the 512-pixel PNG export to generate the existing package sizes. Preserve the icon theme name and admit historical icon bytes only for their published DEB versions.

Keep the settings window label key aligned with the localization catalog. The release metadata readback fixture uses the same public title format as a newly created release and still checks conflicting metadata.
