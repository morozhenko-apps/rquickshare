//! Internal Stage 2 platform contracts backed by the existing Linux adapters.
//!
//! These traits capture the portable boundaries for receive destination authority,
//! single-writer settings persistence, and single-owner application service
//! commands/events without altering the Linux daemon, D-Bus contract, or defaults.

use std::fs::File;
use std::io;
use std::path::Path;

/// Held outgoing read-only source file authority.
///
/// Protocol-relative names never authorize reopening a path or substituting another
/// filesystem object after acquisition.
pub(crate) trait SendSourceFileContract {
    fn relative_name(&self) -> &str;
    fn size(&self) -> u64;
    fn memory_bytes(&self) -> u64;
    fn read_chunk_at(&self, offset: u64, buffer: &mut [u8]) -> io::Result<usize>;
}

/// Held outgoing selection authority with validated unique protocol-relative names.
pub(crate) trait SendSelectionContract {
    type File: SendSourceFileContract;

    fn files(&self) -> &[Self::File];
    fn total_bytes(&self) -> u64;
    fn supports_held_read_authority(&self) -> bool;
}

#[cfg(target_os = "linux")]
impl SendSourceFileContract for crate::file_source::OpenedFile {
    fn relative_name(&self) -> &str {
        self.relative_name()
    }

    fn size(&self) -> u64 {
        self.size()
    }

    fn memory_bytes(&self) -> u64 {
        self.memory_bytes()
    }

    fn read_chunk_at(&self, offset: u64, buffer: &mut [u8]) -> io::Result<usize> {
        self.read_chunk_at(offset, buffer)
    }
}

#[cfg(target_os = "linux")]
impl SendSelectionContract for crate::file_source::OpenedSelection {
    type File = crate::file_source::OpenedFile;

    fn files(&self) -> &[Self::File] {
        self.files()
    }

    fn total_bytes(&self) -> u64 {
        self.total_bytes()
    }

    fn supports_held_read_authority(&self) -> bool {
        true
    }
}

/// Held receive destination authority.
///
/// A canonical path string alone cannot stand in for held destination authority;
/// adapters without safe publication support must report `false` and fail closed.
pub(crate) trait ReceiveDestinationContract {
    fn display_path(&self) -> &Path;
    fn supports_safe_publication(&self) -> bool;
    fn open_received_member(&self, relative: &str) -> io::Result<File>;
}

impl ReceiveDestinationContract for crate::receive::Root {
    fn display_path(&self) -> &Path {
        self.display()
    }

    fn supports_safe_publication(&self) -> bool {
        cfg!(any(target_os = "linux", target_os = "windows"))
    }

    fn open_received_member(&self, relative: &str) -> io::Result<File> {
        #[cfg(any(target_os = "linux", target_os = "windows"))]
        {
            self.open_received(relative)
        }
        #[cfg(not(any(target_os = "linux", target_os = "windows")))]
        {
            let _ = relative;
            Err(io::Error::new(
                io::ErrorKind::Unsupported,
                "safe held-authority receive member opening is not implemented on this target",
            ))
        }
    }
}

/// Single-writer transactional settings persistence boundary.
pub(crate) trait SettingsStoreContract {
    type Snapshot;
    type Edit;
    type Base;
    type Error;

    fn load_snapshot(&self) -> Result<Self::Snapshot, Self::Error>;
    fn save_edit(&self, edit: Self::Edit) -> Result<Self::Snapshot, Self::Error>;
    fn save_visibility(
        &self,
        base: Self::Base,
        request: String,
        visibility: u8,
    ) -> Result<(Self::Snapshot, bool), Self::Error>;
}

#[cfg(target_os = "linux")]
impl<I: crate::service::native_settings::PersistenceIo> SettingsStoreContract
    for crate::service::native_settings::Store<I>
{
    type Snapshot = crate::service::native_settings::Snapshot;
    type Edit = crate::service::native_settings::Edit;
    type Base = crate::service::native_settings::Base;
    type Error = crate::service::native_settings::StoreError;

    fn load_snapshot(&self) -> Result<Self::Snapshot, Self::Error> {
        self.load()
    }

    fn save_edit(&self, edit: Self::Edit) -> Result<Self::Snapshot, Self::Error> {
        self.save(edit)
    }

    fn save_visibility(
        &self,
        base: Self::Base,
        request: String,
        visibility: u8,
    ) -> Result<(Self::Snapshot, bool), Self::Error> {
        crate::service::native_settings::Store::save_visibility(self, base, request, visibility)
    }
}

/// Portable command error taxonomy for the single-owner application service.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum OwnerError {
    InvalidInput,
    Capacity,
    UnknownClient,
    UnknownUpload,
    UnknownSnapshot,
    InvalidState,
    UnknownSelection,
    UnknownTransfer,
    UnknownEndpoint,
    WrongOwner,
    ReplayConflict,
    RequestExpired,
    StaleConsent,
    StaleControl,
    Unsynchronized,
    NotRunning,
    Busy,
    Exhausted,
}

#[cfg(target_os = "linux")]
impl From<crate::service::Error> for OwnerError {
    fn from(error: crate::service::Error) -> Self {
        match error {
            crate::service::Error::InvalidInput => Self::InvalidInput,
            crate::service::Error::Capacity => Self::Capacity,
            crate::service::Error::UnknownClient => Self::UnknownClient,
            crate::service::Error::UnknownUpload => Self::UnknownUpload,
            crate::service::Error::UnknownSnapshot => Self::UnknownSnapshot,
            crate::service::Error::InvalidState => Self::InvalidState,
            crate::service::Error::UnknownSelection => Self::UnknownSelection,
            crate::service::Error::UnknownTransfer => Self::UnknownTransfer,
            crate::service::Error::UnknownEndpoint => Self::UnknownEndpoint,
            crate::service::Error::WrongOwner => Self::WrongOwner,
            crate::service::Error::ReplayConflict => Self::ReplayConflict,
            crate::service::Error::RequestExpired => Self::RequestExpired,
            crate::service::Error::StaleConsent => Self::StaleConsent,
            crate::service::Error::StaleControl => Self::StaleControl,
            crate::service::Error::Unsynchronized => Self::Unsynchronized,
            crate::service::Error::NotRunning => Self::NotRunning,
            crate::service::Error::Busy => Self::Busy,
            crate::service::Error::Exhausted => Self::Exhausted,
        }
    }
}

/// Portable intent commands submitted to the single session owner.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum OwnerCommand<Client, Transfer> {
    Disconnect {
        client: Client,
    },
    RespondConsent {
        client: Client,
        transfer: Transfer,
        consent_revision: u64,
        accept: bool,
    },
    CancelTransfer {
        client: Client,
        transfer: Transfer,
    },
    BeginShutdown,
    FinishShutdown,
}

/// Bounded observable events emitted by the session owner.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum OwnerEvent<Transfer> {
    SnapshotReset { revision: u64 },
    EndpointsChanged { revision: u64 },
    TransferChanged { transfer: Transfer, revision: u64 },
    LifecycleChanged { revision: u64 },
}

/// Single-owner application service contract.
///
/// Serializes client commands and consent decisions, rejects stale commands after
/// cancellation/expiry/desynchronization, and supports authoritative snapshot
/// reconnection after event loss.
pub(crate) trait ServiceOwnerContract {
    type Client: Copy + Eq;
    type Transfer: Copy + Eq;
    type Snapshot;
    type Control;

    fn connect_client(&mut self) -> Result<Self::Client, OwnerError>;
    fn authoritative_snapshot(
        &mut self,
        client: Self::Client,
    ) -> Result<Self::Snapshot, OwnerError>;
    fn submit_command(
        &mut self,
        command: OwnerCommand<Self::Client, Self::Transfer>,
    ) -> Result<(), OwnerError>;
    fn next_pending_control(&self) -> Option<Self::Control>;
    fn acknowledge_pending_control(&mut self, control: Self::Control) -> Result<(), OwnerError>;
    fn mark_event_loss(&mut self) -> Result<(), OwnerError>;
}

#[cfg(target_os = "linux")]
impl ServiceOwnerContract for crate::service::Coordinator {
    type Client = crate::service::ClientId;
    type Transfer = crate::service::TransferId;
    type Snapshot = crate::service::Snapshot;
    type Control = crate::service::ControlIntent;

    fn connect_client(&mut self) -> Result<Self::Client, OwnerError> {
        self.connect().map_err(OwnerError::from)
    }

    fn authoritative_snapshot(
        &mut self,
        client: Self::Client,
    ) -> Result<Self::Snapshot, OwnerError> {
        self.snapshot(client).map_err(OwnerError::from)
    }

    fn submit_command(
        &mut self,
        command: OwnerCommand<Self::Client, Self::Transfer>,
    ) -> Result<(), OwnerError> {
        match command {
            OwnerCommand::Disconnect { client } => self.disconnect(client),
            OwnerCommand::RespondConsent {
                client,
                transfer,
                consent_revision,
                accept,
            } => self.respond(client, transfer, consent_revision, accept),
            OwnerCommand::CancelTransfer { client, transfer } => self.cancel(client, transfer),
            OwnerCommand::BeginShutdown => self.begin_shutdown(),
            OwnerCommand::FinishShutdown => self.finish_shutdown(),
        }
        .map_err(OwnerError::from)
    }

    fn next_pending_control(&self) -> Option<Self::Control> {
        self.next_control()
    }

    fn acknowledge_pending_control(&mut self, control: Self::Control) -> Result<(), OwnerError> {
        self.acknowledge_control(control).map_err(OwnerError::from)
    }

    fn mark_event_loss(&mut self) -> Result<(), OwnerError> {
        self.mark_desynchronized().map_err(OwnerError::from)
    }
}
