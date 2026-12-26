//! Five-axis capability resolution for portable service boundaries.
//!
//! Each capability is resolved independently from build support, OS support,
//! hardware availability, permission state, and current runtime availability.
//! Unavailable reasons are preserved separately so losing Bluetooth leaves
//! eligible LAN operations usable and losing safe storage blocks file admission.

use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub(crate) enum CapabilityKind {
    LanDiscovery,
    LanTransport,
    BluetoothDiscovery,
    BluetoothTransport,
    SafeReceiveStorage,
    SafeSendSource,
    SettingsPersistence,
    SessionService,
    Notifications,
    Clipboard,
    FileReveal,
}

impl CapabilityKind {
    pub(crate) const ALL: [Self; 11] = [
        Self::LanDiscovery,
        Self::LanTransport,
        Self::BluetoothDiscovery,
        Self::BluetoothTransport,
        Self::SafeReceiveStorage,
        Self::SafeSendSource,
        Self::SettingsPersistence,
        Self::SessionService,
        Self::Notifications,
        Self::Clipboard,
        Self::FileReveal,
    ];
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum AxisState {
    Available,
    Unavailable,
    Unknown,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum PermissionState {
    Granted,
    Denied,
    Unknown,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum UnavailableReason {
    NotBuilt,
    UnsupportedOs,
    HardwareUnavailable,
    PermissionDenied,
    RuntimeUnavailable,
    NotProbed,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum CapabilityResolution {
    Available,
    Unavailable(UnavailableReason),
}

impl CapabilityResolution {
    pub(crate) fn is_available(self) -> bool {
        matches!(self, Self::Available)
    }

    pub(crate) fn reason(self) -> Option<UnavailableReason> {
        match self {
            Self::Available => None,
            Self::Unavailable(reason) => Some(reason),
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct CapabilityInput {
    pub(crate) build_supported: bool,
    pub(crate) os_supported: bool,
    pub(crate) hardware: AxisState,
    pub(crate) permission: PermissionState,
    pub(crate) runtime: AxisState,
}

impl CapabilityInput {
    pub(crate) const fn new(build_supported: bool, os_supported: bool) -> Self {
        Self {
            build_supported,
            os_supported,
            hardware: AxisState::Unknown,
            permission: PermissionState::Unknown,
            runtime: AxisState::Unknown,
        }
    }

    pub(crate) const fn assumed_ready(build_supported: bool, os_supported: bool) -> Self {
        Self {
            build_supported,
            os_supported,
            hardware: AxisState::Available,
            permission: PermissionState::Granted,
            runtime: AxisState::Available,
        }
    }

    pub(crate) fn resolve(self) -> CapabilityResolution {
        if !self.build_supported {
            return CapabilityResolution::Unavailable(UnavailableReason::NotBuilt);
        }
        if !self.os_supported {
            return CapabilityResolution::Unavailable(UnavailableReason::UnsupportedOs);
        }
        match self.hardware {
            AxisState::Unavailable => {
                return CapabilityResolution::Unavailable(UnavailableReason::HardwareUnavailable);
            }
            AxisState::Unknown => {
                return CapabilityResolution::Unavailable(UnavailableReason::NotProbed);
            }
            AxisState::Available => {}
        }
        match self.permission {
            PermissionState::Denied => {
                return CapabilityResolution::Unavailable(UnavailableReason::PermissionDenied);
            }
            PermissionState::Unknown => {
                return CapabilityResolution::Unavailable(UnavailableReason::NotProbed);
            }
            PermissionState::Granted => {}
        }
        match self.runtime {
            AxisState::Available => CapabilityResolution::Available,
            AxisState::Unavailable => {
                CapabilityResolution::Unavailable(UnavailableReason::RuntimeUnavailable)
            }
            AxisState::Unknown => CapabilityResolution::Unavailable(UnavailableReason::NotProbed),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct CapabilitySet {
    entries: BTreeMap<CapabilityKind, CapabilityInput>,
}

impl CapabilitySet {
    /// Baseline build and OS support for the current compilation target.
    ///
    /// Linux retains full default support for existing native adapters. Non-Linux
    /// targets keep LAN core transport/discovery buildable while marking native
    /// safe-storage, settings persistence, and session-service adapters unsupported
    /// until their platform stages land.
    pub(crate) fn for_current_target() -> Self {
        let is_linux = cfg!(target_os = "linux");
        let has_experimental = cfg!(feature = "experimental");
        let mut entries = BTreeMap::new();

        for kind in CapabilityKind::ALL {
            let input = match kind {
                CapabilityKind::LanDiscovery | CapabilityKind::LanTransport => {
                    CapabilityInput::assumed_ready(true, true)
                }
                CapabilityKind::BluetoothDiscovery => {
                    CapabilityInput::assumed_ready(has_experimental, true)
                }
                CapabilityKind::BluetoothTransport => {
                    CapabilityInput::assumed_ready(has_experimental, is_linux)
                }
                CapabilityKind::SafeReceiveStorage | CapabilityKind::SafeSendSource => {
                    CapabilityInput::assumed_ready(
                        true,
                        cfg!(any(target_os = "linux", target_os = "windows")),
                    )
                }
                CapabilityKind::SettingsPersistence
                | CapabilityKind::SessionService
                | CapabilityKind::Notifications
                | CapabilityKind::Clipboard
                | CapabilityKind::FileReveal => CapabilityInput::assumed_ready(true, is_linux),
            };
            entries.insert(kind, input);
        }

        Self { entries }
    }

    /// Native adapters must verify runtime axes before reporting availability to
    /// diagnostics or an external client.
    pub(crate) fn unprobed_for_current_target() -> Self {
        let mut caps = Self::for_current_target();
        for input in caps.entries.values_mut() {
            input.hardware = AxisState::Unknown;
            input.permission = PermissionState::Unknown;
            input.runtime = AxisState::Unknown;
        }
        caps
    }

    pub(crate) fn set_input(&mut self, kind: CapabilityKind, input: CapabilityInput) {
        self.entries.insert(kind, input);
    }

    pub(crate) fn with_hardware(mut self, kind: CapabilityKind, state: AxisState) -> Self {
        if let Some(entry) = self.entries.get_mut(&kind) {
            entry.hardware = state;
        }
        self
    }

    pub(crate) fn with_permission(mut self, kind: CapabilityKind, state: PermissionState) -> Self {
        if let Some(entry) = self.entries.get_mut(&kind) {
            entry.permission = state;
        }
        self
    }

    pub(crate) fn with_runtime(mut self, kind: CapabilityKind, state: AxisState) -> Self {
        if let Some(entry) = self.entries.get_mut(&kind) {
            entry.runtime = state;
        }
        self
    }

    pub(crate) fn status(&self, kind: CapabilityKind) -> CapabilityResolution {
        self.entries
            .get(&kind)
            .copied()
            .map(CapabilityInput::resolve)
            .unwrap_or(CapabilityResolution::Unavailable(
                UnavailableReason::NotProbed,
            ))
    }

    pub(crate) fn unavailable_reasons(&self) -> Vec<(CapabilityKind, UnavailableReason)> {
        self.entries
            .iter()
            .filter_map(|(kind, input)| input.resolve().reason().map(|reason| (*kind, reason)))
            .collect()
    }

    /// Eligible LAN operations remain usable even when Bluetooth is absent or denied.
    pub(crate) fn lan_eligible(&self) -> bool {
        self.status(CapabilityKind::LanDiscovery).is_available()
            && self.status(CapabilityKind::LanTransport).is_available()
    }

    /// Losing safe storage prevents admission of affected incoming files.
    pub(crate) fn can_admit_file_receive(&self) -> bool {
        self.status(CapabilityKind::SafeReceiveStorage)
            .is_available()
    }

    /// Losing held outgoing source authority prevents admission of outgoing files.
    pub(crate) fn can_admit_file_send(&self) -> bool {
        self.status(CapabilityKind::SafeSendSource).is_available()
    }
}
