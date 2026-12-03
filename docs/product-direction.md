# rQuickShare product direction

rQuickShare is an independently maintained nearby-sharing client based on [Martichou/rquickshare](https://github.com/Martichou/rquickshare). Its purpose is to make direct sharing between a computer and nearby devices comfortable, predictable and safe.

The product name is rQuickShare. Platform packages may use different package identifiers, but should not create competing product identities or overwrite original upstream builds without an explicit migration.

## Everyday sharing

The native Linux desktop client discovers devices, sends files and text, and presents incoming transfers with explicit Accept and Decline controls. Verification information must remain tied to the actual transfer and peer identity. The tray card is small, while a separate view presents ongoing and completed transfers.

Convenience should not come at the cost of trust. A peer's visible name or network address alone is not proof that two routes belong to the same device. Paired identity requires authenticated, session-bound evidence. Unknown peers continue to require appropriate consent.

## Reliability

Transfer work has an identifiable owner and a bounded lifetime. Rejecting or cancelling must not turn into false success. Interrupted transfers must not reveal unrelated files, and partial output must not masquerade as completed data. UI presentation cannot silently change protocol outcomes.

Discovery, Bluetooth, local network transport, filesystem access and desktop presentation are separate failure domains. The app should keep working when one optional integration is unavailable and should explain uncertainty instead of fabricating a successful transfer.

## Desktop and interoperability

The native experience currently centers on Linux and interaction with Android Quick Share devices. Additional platform work is a separate technical and physical acceptance decision, not a promise attached to a roadmap date.

X11 and additional Linux desktop environment support remain possible future extensions, not planned work. Any future evaluation must preserve tray behavior, explicit consent, screen-lock privacy and notification safety, and validate actual desktop/session compatibility before advertising support.

The following directions are retained for future evaluation, not active implementation tasks or release commitments:

- **Native Windows 11:** nearby device discovery, file sending and receiving, explicit incoming consent and a compact system tray interface. Future acceptance requires reliable transfers with supported Quick Share peers, correct DPI scaling, tray positioning and multi-monitor behavior, accessible controls and clear transfer states. Windows is not supported by the current native release.
- **Google Account sign-in and device recognition:** investigate optional account-based recognition through authorized interfaces where available. Protect account data and keep anonymous local sharing available without sign-in. Feasibility and interoperability are not yet established.
- **Apple AirDrop interoperability:** research sending and receiving files with Apple devices using AirDrop-compatible technology. Evaluate interoperable discovery, explicit consent and reliable transfers where technically feasible; keep AirDrop and Quick Share identities distinct. AirDrop is not currently supported.

Preserve the upstream project's GPL-3.0 licensing and attribution. Real device compatibility, native UI usability and secure transfer behavior take precedence over expanding feature claims.
