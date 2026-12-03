# Native Linux development

The supported desktop uses KDE Plasma Wayland and Layer Shell on Ubuntu 26.04 amd64. The GTK4 crate is separate from the retained Tauri GTK3 stack. See the [architecture contract](../docs/RQUICKSHARE_ARCHITECTURE.md) and [product scope](../docs/RQUICKSHARE_PRODUCT.md).

## Build

Required: Rust >=1.93, GTK4 >=4.12 development files, GTK4 Layer Shell development/runtime, fontconfig/libseccomp development files, Bubblewrap, Glycin loaders >=2.1, pkg-config and core build dependencies.

From the repository root:

```sh
cargo +stable build --locked --manifest-path native_desktop/Cargo.toml
```

Normal launch delegates to the desktop user service and uses the existing daemon. A development checkout without installed assets uses the explicit foreground `rquickshare --service` worker and a separately started daemon. Never run beside another sharing transport owner. Missing daemon or graphical prerequisites must be explicit, not disguised as preview. Hiding or quitting the GUI does not cancel admitted daemon work.

## Isolated preview and tests

The explicit preview is synthetic and cannot send, accept or acquire real content. It does not prove Wayland placement or peer interoperability. Build the sandboxed preview helper before running relevant fixtures; never substitute an unsandboxed decoder.

```sh
GTK_A11Y=none GDK_BACKEND=x11 GSK_RENDERER=cairo \
dbus-run-session --config-file docs/prototypes/preview-bus.conf -- \
xvfb-run -a native_desktop/target/debug/rquickshare \
  --preview-output panel.png --preview-page incoming
```

Pages: nearby, incoming, transfers. Explicit `--preview-mode compact` or `--preview-mode full` selects synthetic surfaces.

```sh
GTK_A11Y=none GDK_BACKEND=x11 GSK_RENDERER=cairo \
dbus-run-session --config-file docs/prototypes/preview-bus.conf -- \
xvfb-run -a cargo +stable test --locked --manifest-path native_desktop/Cargo.toml
```

Fixtures use isolated brokers and displays, not the user's real tray. For real-device checks, follow [testing](../docs/RQUICKSHARE_TESTING.md).

## File-manager entry

```sh
rquickshare send -- ./example.txt 'file:///path/to/example%20file'
```

The CLI prepares local files/folders for the existing panel; it does not send automatically. The user must choose a recipient and explicitly send. Preparation failures preserve existing selections.

Use [packaging/README.md](packaging/README.md) for Debian build and verification. Login startup is opt-in; installation and preview do not enable or start services.
