# Building and checking rQuickShare

See the [documentation index](docs/README.md) for product scope, architecture, operations, testing and status. Native Linux is the supported product; retained Tauri tooling is not a supported-platform claim.

## Prerequisites

Use stable Rust for tests and Clippy, nightly Rust for the repository rustfmt configuration, Node.js 24 and pnpm 9.7.0. Use locked dependencies.

On Debian/Ubuntu, the retained core/Tauri build requires:

```sh
sudo apt-get install protobuf-compiler libdbus-1-dev libgtk-3-dev \
  libayatana-appindicator3-dev librsvg2-dev libsoup-3.0-dev \
  libjavascriptcoregtk-4.1-dev libwebkit2gtk-4.1-dev
```

Native GTK4 dependencies and isolated preview instructions are in [native development](native_desktop/README.md).

## Build

From the repository root:

```sh
cargo +stable build --locked --manifest-path native_desktop/Cargo.toml
python3 scripts/native_deb.py build
```

The native Debian builder stages and verifies the archive without installing it or enabling services. See [native packaging](native_desktop/packaging/README.md).

From `app/main`, for retained frontend/Tauri development:

```sh
pnpm install --frozen-lockfile
pnpm dev
pnpm exec tauri build --debug --bundles deb
pnpm build
```

## Source checks

From `core_lib`:

```sh
cargo +stable test --all-features
cargo +stable clippy --all-features --all-targets -- -D warnings
```

From `app/main/src-tauri`:

```sh
cargo +nightly fmt --all --check
cargo +stable test --no-default-features --bin rquickshare
cargo +stable clippy --no-default-features --all-targets -- -D warnings
```

From `app/main`:

```sh
pnpm lint
pnpm ts-check
pnpm exec vitest run
```

Core broker fixtures require dbus-daemon. Native GTK checks require the isolated display and preview helper described in [native development](native_desktop/README.md). For packaging/distribution tests, use Python >=3.11, Debian tooling and an isolated environment with applicable requirements:

```sh
python3 -m venv .venv-checks
.venv-checks/bin/python -m pip install -r scripts/requirements-ci.txt -r scripts/requirements-r2.txt
.venv-checks/bin/python -m unittest discover -s scripts/tests -v
```

The workflow files and scripts own exact current commands. Source validation runs once at the final applicable gate, with known flaky/race-sensitive checks separate. Mode B is a periodic scoped coverage audit, not a release workflow. See [testing](docs/RQUICKSHARE_TESTING.md).

## Native daemon development

```sh
cargo +stable build --manifest-path core_lib/Cargo.toml --bin rquickshare-daemon --locked
core_lib/target/debug/rquickshare-daemon --check
```

`--check` is an offline settings check. `--settings PATH` is a development override; use `--help` for current options. The daemon owns native settings and can import the legacy settings when no native store exists. Never start a competing transport owner, use sudo for the user-session service or register it as a system service. The default core runner is legacy development tooling. A build does not prove installation, physical peer compatibility or release readiness.
