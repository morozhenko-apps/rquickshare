# rQuickShare status

## Published and candidate versions

Native Linux 1.0.1-1 is the published baseline. Version 1.0.2-1 is the branding and release delivery maintenance candidate, not an additional platform release. [Release notes](https://github.com/morozhenko-apps/rquickshare/releases) own version-specific changes; [open issues](https://github.com/morozhenko-apps/rquickshare/issues?q=is%3Aissue+is%3Aopen) own the active product backlog.

## Known limitations

- [#8: Bluetooth-to-Wi-Fi transfer upgrade](https://github.com/morozhenko-apps/rquickshare/issues/8) — unresolved session-admission/reliability limitation; maintain explicit consent and intended-peer ownership.
- [#16: Verified device grouping](https://github.com/morozhenko-apps/rquickshare/issues/16) — not fully implemented; independent unverified routes may show separate entries.

Neither issue is represented as fixed by the 1.0.1 maintenance scope. Preserve the existing compatible transfer behavior pending evidence for a compatible authenticated admission design. Verified device grouping remains dependent on legitimate identity provisioning and route-specific proof; no unverified grouping is authorized. Universal interoperability and elimination of all security risks are not claimed. Windows, macOS, AirDrop and broader Linux session compatibility are not supported releases.

## Validation state

The 1.0.1 release scope has prior stable regression/dependency review and native candidate evidence, including owner-reported installed smoke acceptance. The 1.0.2 candidate requires its own applicable release checks, installed native acceptance and authorized signed-publication verification. Broader Mode B coverage and upstream maintenance limitations remain open. The residual coverage audit is a separate post-1.0.1 engineering task; it is not evidence that all scenarios are already covered. See [Testing](RQUICKSHARE_TESTING.md) for evidence boundaries. Do not promote historical or source-only observations to current device acceptance.
