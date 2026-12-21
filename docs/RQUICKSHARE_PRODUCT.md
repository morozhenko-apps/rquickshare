# rQuickShare product

## Purpose and supported scope

rQuickShare is an independently maintained nearby-sharing client based on [Martichou/rquickshare](https://github.com/Martichou/rquickshare), distributed under GPL-3.0 with upstream attribution. Preserve one product identity and avoid replacing unrelated upstream packages.

The supported native package is Ubuntu 26.04 amd64 with KDE Plasma Wayland and Layer Shell. Android Quick Share devices are sharing peers, not an additional rQuickShare platform. Other distributions, X11, standard GNOME, Windows and macOS are not supported releases. The preview mode is a UI fixture, not a transfer client.

## User-facing behavior

- Discover compatible nearby peers and choose the intended recipient for files, folders, images or text.
- Start with reception hidden, regardless of the previous live visibility choice; outbound discovery remains independent. Enable reception only through an explicit runtime action.
- Present incoming requests with explicit consent and verification information tied to the actual peer and transfer. Unknown peers require appropriate consent.
- Keep the tray card compact and offer a separate view for ongoing and completed transfers. Hiding the card does not cancel admitted work.
- Expose accurate transfer status, cancellation, received-file location and explicit text copy. Do not open received links or overwrite existing files automatically.
- Use supported nearby and local-network connections without uploading file contents to a developer-operated cloud-storage service. Discovery and connection still require information exchange.

Compatibility depends on peer implementation, permissions and available connections. Preserve independent unverified routes; a visible name or address does not establish identity. Never report full success for interrupted or partial content.

## Future directions

Native Windows 11, macOS, broader Linux desktop/session compatibility, optional authorized account-based device recognition and Apple AirDrop interoperability remain directions for evaluation, not active commitments or supported downloads. Each platform and protocol needs its own implementation, authenticated identity and consent boundaries, usability and physical acceptance. Anonymous local sharing remains available without sign-in; keep distinct protocol identities separate.

Persistent transfer history, protocol-level resume, peer preview expansion and additional payload types are deferred; explicit retry and ordinary sharing safety remain the priority. Existing bounded protocol input handling is retained.

Current limitations and work ownership are in [Status](RQUICKSHARE_STATUS.md). User-facing installation, feedback and privacy policy links are in the [project README](../README.md).

## rQuickShare Native display name

Use **rQuickShare Native** in the launcher, tray, settings, Dolphin actions, package description and future release titles. Attribute the original rQuickShare by Martichou in the README. Keep package, executable, desktop and D-Bus identifiers, APT metadata identity and tag format stable. Historical verification admits only the exact published bytes of renamed assets for DEB versions 1.0.0-1 and 1.0.1-1. New packages must match the source assets. Display changes can be reverted independently of package identity.

The rQuickShare Native mark is maintained in `native_desktop/assets/icons`. Use the 512-pixel PNG export to generate the existing package sizes. Preserve the icon theme name and admit historical icon bytes only for their published DEB versions.

Keep the settings window label key aligned with the localization catalog. The release metadata readback fixture uses the same public title format as a newly created release and still checks conflicting metadata.
