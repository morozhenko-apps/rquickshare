use super::capabilities::{
    AxisState, CapabilityInput, CapabilityKind, CapabilityResolution, CapabilitySet,
    PermissionState, UnavailableReason,
};
use super::contracts::{
    OwnerCommand, OwnerError, OwnerEvent, ReceiveDestinationContract, ServiceOwnerContract,
    SettingsStoreContract,
};

#[test]
fn capability_resolution_preserves_axis_precedence() {
    assert_eq!(
        CapabilityInput {
            build_supported: false,
            os_supported: false,
            hardware: AxisState::Unavailable,
            permission: PermissionState::Denied,
            runtime: AxisState::Unavailable,
        }
        .resolve(),
        CapabilityResolution::Unavailable(UnavailableReason::NotBuilt)
    );
    assert_eq!(
        CapabilityInput {
            build_supported: true,
            os_supported: false,
            hardware: AxisState::Unavailable,
            permission: PermissionState::Denied,
            runtime: AxisState::Unavailable,
        }
        .resolve(),
        CapabilityResolution::Unavailable(UnavailableReason::UnsupportedOs)
    );
    assert_eq!(
        CapabilityInput {
            build_supported: true,
            os_supported: true,
            hardware: AxisState::Unavailable,
            permission: PermissionState::Denied,
            runtime: AxisState::Unavailable,
        }
        .resolve(),
        CapabilityResolution::Unavailable(UnavailableReason::HardwareUnavailable)
    );
    assert_eq!(
        CapabilityInput {
            build_supported: true,
            os_supported: true,
            hardware: AxisState::Available,
            permission: PermissionState::Denied,
            runtime: AxisState::Unavailable,
        }
        .resolve(),
        CapabilityResolution::Unavailable(UnavailableReason::PermissionDenied)
    );
    assert_eq!(
        CapabilityInput {
            build_supported: true,
            os_supported: true,
            hardware: AxisState::Available,
            permission: PermissionState::Granted,
            runtime: AxisState::Unavailable,
        }
        .resolve(),
        CapabilityResolution::Unavailable(UnavailableReason::RuntimeUnavailable)
    );
    assert_eq!(
        CapabilityInput::new(true, true).resolve(),
        CapabilityResolution::Unavailable(UnavailableReason::NotProbed)
    );
    assert_eq!(
        CapabilityInput::assumed_ready(true, true).resolve(),
        CapabilityResolution::Available
    );
}

#[test]
fn losing_bluetooth_keeps_lan_eligible_and_reports_reasons_separately() {
    let caps = CapabilitySet::for_current_target()
        .with_hardware(CapabilityKind::BluetoothDiscovery, AxisState::Unavailable)
        .with_permission(CapabilityKind::BluetoothTransport, PermissionState::Denied)
        .with_runtime(CapabilityKind::Notifications, AxisState::Unavailable);

    assert!(caps.lan_eligible());
    if cfg!(feature = "experimental") {
        assert_eq!(
            caps.status(CapabilityKind::BluetoothDiscovery),
            CapabilityResolution::Unavailable(UnavailableReason::HardwareUnavailable)
        );
    } else {
        assert_eq!(
            caps.status(CapabilityKind::BluetoothDiscovery),
            CapabilityResolution::Unavailable(UnavailableReason::NotBuilt)
        );
    }
    if cfg!(target_os = "linux") {
        assert_eq!(
            caps.status(CapabilityKind::Notifications),
            CapabilityResolution::Unavailable(UnavailableReason::RuntimeUnavailable)
        );
    }
    let reasons = caps.unavailable_reasons();
    assert!(reasons
        .iter()
        .any(|(kind, _)| *kind == CapabilityKind::BluetoothDiscovery));
    assert!(reasons
        .iter()
        .any(|(kind, _)| *kind == CapabilityKind::Notifications));
}

#[test]
fn losing_safe_storage_blocks_file_admission() {
    let caps = CapabilitySet::for_current_target()
        .with_runtime(CapabilityKind::SafeReceiveStorage, AxisState::Unavailable)
        .with_permission(CapabilityKind::SafeSendSource, PermissionState::Denied);

    assert!(!caps.can_admit_file_receive());
    assert!(!caps.can_admit_file_send());
    assert!(caps.lan_eligible());
}

#[test]
fn owner_event_variants_preserve_revision_metadata() {
    let events = [
        OwnerEvent::<u64>::SnapshotReset { revision: 1 },
        OwnerEvent::EndpointsChanged { revision: 2 },
        OwnerEvent::TransferChanged {
            transfer: 7,
            revision: 3,
        },
        OwnerEvent::LifecycleChanged { revision: 4 },
    ];
    assert_eq!(events.len(), 4);
}

#[cfg(target_os = "linux")]
mod linux_parity {
    use super::*;
    use std::fs;
    use std::io::Read;
    use std::os::unix::fs::symlink;

    use crate::receive::ReceivePolicy;
    use crate::service::native_settings::{
        CardMode, DirectoryIntent, Edit, Source, Store, StoreError,
    };
    use crate::service::{ControlAction, Coordinator, Lifecycle, Limits, Phase};

    #[test]
    fn receive_destination_contract_enforces_linux_held_authority() {
        let dir = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("hello.txt"), b"payload").unwrap();
        fs::write(outside.path().join("secret.txt"), b"secret").unwrap();
        symlink(
            outside.path().join("secret.txt"),
            dir.path().join("escape.txt"),
        )
        .unwrap();

        let policy = ReceivePolicy::new(Some(dir.path().to_path_buf()));
        let root = policy.snapshot().pin().unwrap();

        assert!(root.supports_safe_publication());
        assert_eq!(root.display_path(), dir.path());

        let mut file = root.open_received_member("hello.txt").unwrap();
        let mut content = String::new();
        file.read_to_string(&mut content).unwrap();
        assert_eq!(content, "payload");

        assert!(root.open_received_member("escape.txt").is_err());
        assert!(root.open_received_member("../secret.txt").is_err());
    }

    #[test]
    fn settings_store_contract_preserves_transactional_save_and_conflict_rejection() {
        let dir = tempfile::tempdir().unwrap();
        let store = Store::new(dir.path().join("native"), dir.path().join("legacy.json"));

        let initial = store.load_snapshot().unwrap();
        assert_eq!(initial.source, Source::Defaults);

        let saved = store
            .save_edit(Edit {
                base: initial.base.clone(),
                request: "0123456789abcdef0123456789abcdef".into(),
                visibility: 2,
                port: Some(12345),
                card_mode: CardMode::Compact,
                device_name: None,
                directory: DirectoryIntent::Retain,
                recover: false,
            })
            .unwrap();
        assert_eq!(saved.source, Source::Native);
        assert_eq!(saved.base.revision, 1);

        // Reusing stale base with a different request must fail with Conflict.
        let conflict = store.save_edit(Edit {
            base: initial.base,
            request: "fedcba9876543210fedcba9876543210".into(),
            visibility: 0,
            port: None,
            card_mode: CardMode::Compact,
            device_name: None,
            directory: DirectoryIntent::Retain,
            recover: false,
        });
        assert!(matches!(conflict, Err(StoreError::Conflict)));
    }

    #[test]
    fn service_owner_contract_enforces_stale_rejection_event_loss_and_shutdown() {
        let mut owner = Coordinator::new(42, Limits::default()).unwrap();
        let client = owner.connect_client().unwrap();

        let transfer = owner.register_inbound().unwrap();
        owner.observe(transfer, Phase::AwaitingConsent).unwrap();

        let snap = owner.authoritative_snapshot(client).unwrap();
        assert!(snap.synchronized);
        let consent_rev = snap
            .transfers
            .iter()
            .find(|t| t.id == transfer)
            .and_then(|t| t.consent_revision)
            .unwrap();

        // Wrong consent revision must be rejected as stale.
        assert_eq!(
            owner.submit_command(OwnerCommand::RespondConsent {
                client,
                transfer,
                consent_revision: consent_rev + 1,
                accept: true,
            }),
            Err(OwnerError::StaleConsent)
        );

        // Event loss blocks consent until state is resynchronized, while snapshot remains readable.
        owner.mark_event_loss().unwrap();
        let desync_snap = owner.authoritative_snapshot(client).unwrap();
        assert!(!desync_snap.synchronized);
        assert_eq!(
            owner.submit_command(OwnerCommand::RespondConsent {
                client,
                transfer,
                consent_revision: consent_rev,
                accept: true,
            }),
            Err(OwnerError::Unsynchronized)
        );

        // Cancellation is still accepted during desynchronization and produces a Cancel control intent.
        owner
            .submit_command(OwnerCommand::CancelTransfer { client, transfer })
            .unwrap();
        let intent = owner.next_pending_control().unwrap();
        assert_eq!(intent.action, ControlAction::Cancel);
        owner.acknowledge_pending_control(intent).unwrap();

        // Acknowledging the same control intent again must fail as stale.
        assert_eq!(
            owner.acknowledge_pending_control(intent),
            Err(OwnerError::StaleControl)
        );

        // Observe terminal Cancelled and verify clean shutdown drain.
        owner.observe(transfer, Phase::Cancelled).unwrap();
        owner.submit_command(OwnerCommand::BeginShutdown).unwrap();
        owner.submit_command(OwnerCommand::FinishShutdown).unwrap();
        let final_snap = owner.authoritative_snapshot(client).unwrap();
        assert_eq!(final_snap.lifecycle, Lifecycle::Stopped);
    }
}
