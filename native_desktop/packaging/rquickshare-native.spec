Name:           rquickshare-native
Version:        %{native_version}
Release:        %{native_revision}%{?dist}
Summary:        Native nearby file and text sharing
License:        GPL-3.0-only AND Apache-2.0 AND BSD-2-Clause AND BSD-3-Clause AND CC0-1.0 AND ISC AND MIT AND MPL-2.0 AND Unicode-3.0 AND Unicode-DFS-2016 AND (0BSD OR Apache-2.0 OR MIT) AND (Apache-2.0 OR Apache-2.0 WITH LLVM-exception OR MIT) AND (Apache-2.0 OR BSD-2-Clause OR MIT) AND (Apache-2.0 OR BSD-3-Clause OR MIT) AND (Apache-2.0 OR BSD-3-Clause) AND (Apache-2.0 OR BSL-1.0) AND (Apache-2.0 OR MIT OR Zlib) AND (Apache-2.0 OR MIT) AND (BSD-3-Clause OR MIT) AND (LGPL-2.1-or-later OR MPL-2.0) AND (MIT OR Unlicense)
URL:            https://github.com/morozhenko-apps/rquickshare
Source0:        %{name}-%{version}.tar.gz
ExclusiveArch:  x86_64
BuildRequires:  binutils
BuildRequires:  redhat-rpm-config
BuildRequires:  cargo
BuildRequires:  rust >= 1.93
BuildRequires:  gcc
BuildRequires:  gcc-c++
BuildRequires:  make
BuildRequires:  pkgconf-pkg-config
BuildRequires:  protobuf-compiler
BuildRequires:  dbus-devel
BuildRequires:  systemd-devel
BuildRequires:  gtk4-devel >= 4.12
BuildRequires:  gtk4-layer-shell-devel
BuildRequires:  fontconfig-devel
BuildRequires:  libseccomp-devel
BuildRequires:  python3
BuildRequires:  desktop-file-utils
BuildRequires:  appstream
Requires:       systemd
Requires:       systemd-pam
Requires:       dbus-broker
Requires:       bluez
Requires:       xdg-desktop-portal
Requires:       gtk4 >= 4.12
Requires:       gtk4-layer-shell
Requires:       bubblewrap
Requires:       glycin-loaders >= 2.1
Recommends:     xdg-desktop-portal-kde
Conflicts:      rquickshare
# Preserve exact, hash-bound worker bytes after staging; automatic ELF Requires remain enabled.
%global debug_package %{nil}
%global __strip /usr/bin/true

%description
rQuickShare Native is a GTK4 nearby sharing client with a user-session daemon
and explicit recipient selection and incoming consent. Fedora KDE Wayland
candidate; no other desktop/session combination is implied.

%prep
%autosetup -n %{name}-%{version}

%build
# Revalidate the exact locked and vendored dependency notices offline before compilation.
python3 scripts/native_rpm_licenses.py verify
# Keep the distribution hardening flags, but exclude debug sections before hashing.
export RUSTFLAGS="${RUSTFLAGS:-} -Cdebuginfo=0 -Cstrip=debuginfo"
cargo build --offline --locked --release --manifest-path core_lib/Cargo.toml --bin rquickshare-daemon
cargo build --offline --locked --release --manifest-path native_desktop/Cargo.toml --bin rquickshare --bin rquickshare-preview-helper

%install
for binary in core_lib/target/release/rquickshare-daemon native_desktop/target/release/rquickshare native_desktop/target/release/rquickshare-preview-helper; do
    sections=$(readelf -SW "$binary")
    if printf '%%s\n' "$sections" | grep -Eq '\.(debug_|zdebug_|gnu_debugdata)'; then
        echo "Unexpected native debug sections" >&2
        exit 1
    fi
done
mkdir -p %{buildroot}
python3 scripts/native_rpm.py stage %{buildroot}
desktop-file-validate %{buildroot}/usr/share/applications/io.github.morozhenko_apps.RQuickShare.desktop
appstreamcli validate --no-net --strict --pedantic %{buildroot}/usr/share/metainfo/io.github.morozhenko_apps.RQuickShare.metainfo.xml

%posttrans -p /bin/sh
# Same readiness contract as DEB, without the Debian-only migration.
set -- configure
unset DPKG_ROOT
@POSTINST_READY@

%postun -p /bin/sh
[ "$1" = 0 ] || exit 0
set -- remove
unset DPKG_ROOT
@POSTRM_READY@

%files
%license /usr/share/licenses/%{name}/LICENSE
%license /usr/share/licenses/%{name}/THIRD_PARTY_LICENSES.txt
%doc /usr/share/doc/%{name}/README.md
/usr/bin/rquickshare
/usr/libexec/rquickshare-daemon
/usr/libexec/rquickshare-preview-helper
/usr/lib/systemd/user/rquickshare-daemon.service
/usr/lib/systemd/user/rquickshare-desktop.service
/usr/share/applications/io.github.morozhenko_apps.RQuickShare.desktop
/usr/share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.service
/usr/share/dbus-1/services/io.github.morozhenko_apps.RQuickShare.Desktop.service
/usr/share/kio/servicemenus/io.github.morozhenko_apps.RQuickShare.Send.desktop
/usr/share/icons/hicolor/32x32/apps/rquickshare.png
/usr/share/icons/hicolor/128x128/apps/rquickshare.png
/usr/share/icons/hicolor/256x256/apps/rquickshare.png
/usr/share/metainfo/io.github.morozhenko_apps.RQuickShare.metainfo.xml
/usr/share/rquickshare-native/ready-v1.sha256
