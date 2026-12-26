use super::capabilities::{
    AxisState, CapabilityInput, CapabilityKind, CapabilityResolution, CapabilitySet,
    PermissionState, UnavailableReason,
};
use super::contracts::OwnerEvent;
#[cfg(target_os = "linux")]
use super::contracts::{
    OwnerCommand, OwnerError, ReceiveDestinationContract, SendSelectionContract,
    SendSourceFileContract, ServiceOwnerContract, SettingsStoreContract,
};

#[test]
fn given_five_capability_axes_when_resolved_then_precedence_and_reasons_hold() {
    // Arrange
    let cases = [
        (
            CapabilityInput {
                build_supported: false,
                os_supported: false,
                hardware: AxisState::Unavailable,
                permission: PermissionState::Denied,
                runtime: AxisState::Unavailable,
            },
            CapabilityResolution::Unavailable(UnavailableReason::NotBuilt),
        ),
        (
            CapabilityInput {
                build_supported: true,
                os_supported: false,
                hardware: AxisState::Unavailable,
                permission: PermissionState::Denied,
                runtime: AxisState::Unavailable,
            },
            CapabilityResolution::Unavailable(UnavailableReason::UnsupportedOs),
        ),
        (
            CapabilityInput {
                build_supported: true,
                os_supported: true,
                hardware: AxisState::Unavailable,
                permission: PermissionState::Denied,
                runtime: AxisState::Unavailable,
            },
            CapabilityResolution::Unavailable(UnavailableReason::HardwareUnavailable),
        ),
        (
            CapabilityInput {
                build_supported: true,
                os_supported: true,
                hardware: AxisState::Available,
                permission: PermissionState::Denied,
                runtime: AxisState::Unavailable,
            },
            CapabilityResolution::Unavailable(UnavailableReason::PermissionDenied),
        ),
        (
            CapabilityInput {
                build_supported: true,
                os_supported: true,
                hardware: AxisState::Available,
                permission: PermissionState::Granted,
                runtime: AxisState::Unavailable,
            },
            CapabilityResolution::Unavailable(UnavailableReason::RuntimeUnavailable),
        ),
        (
            CapabilityInput::new(true, true),
            CapabilityResolution::Unavailable(UnavailableReason::NotProbed),
        ),
        (
            CapabilityInput::assumed_ready(true, true),
            CapabilityResolution::Available,
        ),
    ];

    // Act / Assert
    for (input, expected) in cases {
        let resolved = input.resolve();
        assert_eq!(resolved, expected);
        assert_eq!(
            resolved.is_available(),
            matches!(expected, CapabilityResolution::Available)
        );
        assert_eq!(
            resolved.reason(),
            match expected {
                CapabilityResolution::Available => None,
                CapabilityResolution::Unavailable(reason) => Some(reason),
            }
        );
    }
}

#[test]
fn given_bluetooth_and_notification_failures_when_evaluated_then_lan_remains_eligible_and_reasons_stay_separate(
) {
    // Arrange
    let caps = CapabilitySet::for_current_target()
        .with_hardware(CapabilityKind::BluetoothDiscovery, AxisState::Unavailable)
        .with_permission(CapabilityKind::BluetoothTransport, PermissionState::Denied)
        .with_runtime(CapabilityKind::Notifications, AxisState::Unavailable);

    // Act
    let lan_eligible = caps.lan_eligible();
    let reasons = caps.unavailable_reasons();

    // Assert
    assert!(lan_eligible);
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
    assert!(reasons
        .iter()
        .any(|(kind, _)| *kind == CapabilityKind::BluetoothDiscovery));
    assert!(reasons
        .iter()
        .any(|(kind, _)| *kind == CapabilityKind::Notifications));
    assert!(!reasons.iter().any(|(kind, _)| matches!(
        kind,
        CapabilityKind::LanDiscovery | CapabilityKind::LanTransport
    )));
}

#[test]
fn given_safe_storage_loss_when_file_admission_checked_then_receive_and_send_are_blocked_while_lan_stays_eligible(
) {
    // Arrange
    let caps = CapabilitySet::for_current_target()
        .with_runtime(CapabilityKind::SafeReceiveStorage, AxisState::Unavailable)
        .with_permission(CapabilityKind::SafeSendSource, PermissionState::Denied);

    // Act / Assert
    assert!(!caps.can_admit_file_receive());
    assert!(!caps.can_admit_file_send());
    assert!(caps.lan_eligible());
}

#[test]
fn given_custom_capability_override_when_updated_then_status_reflects_new_input() {
    // Arrange
    let mut caps = CapabilitySet::for_current_target();

    // Act
    caps.set_input(
        CapabilityKind::LanTransport,
        CapabilityInput {
            build_supported: true,
            os_supported: true,
            hardware: AxisState::Available,
            permission: PermissionState::Denied,
            runtime: AxisState::Available,
        },
    );

    // Assert
    assert_eq!(
        caps.status(CapabilityKind::LanTransport),
        CapabilityResolution::Unavailable(UnavailableReason::PermissionDenied)
    );
    assert!(!caps.lan_eligible());
}

#[test]
fn given_owner_events_when_compared_then_variant_and_revision_distinguish_events() {
    // Arrange
    let reset = OwnerEvent::<u64>::SnapshotReset { revision: 1 };
    let endpoints = OwnerEvent::<u64>::EndpointsChanged { revision: 1 };
    let transfer_a = OwnerEvent::TransferChanged {
        transfer: 7,
        revision: 2,
    };
    let transfer_b = OwnerEvent::TransferChanged {
        transfer: 8,
        revision: 2,
    };
    let lifecycle = OwnerEvent::<u64>::LifecycleChanged { revision: 3 };

    // Act / Assert
    assert_ne!(reset, endpoints);
    assert_ne!(transfer_a, transfer_b);
    assert_ne!(endpoints, lifecycle);
    assert_eq!(
        transfer_a,
        OwnerEvent::TransferChanged {
            transfer: 7,
            revision: 2
        }
    );
}

#[test]
fn given_windows_reserved_device_names_when_validated_then_all_are_rejected() {
    // Arrange
    use super::windows_name::{validate_windows_component, WindowsNameError};
    let reserved = [
        "CON",
        "con",
        "PRN.txt",
        "aux.tar.gz",
        "NUL",
        "COM1",
        "com9.log",
        "LPT1",
        "lpt9.bin",
        "con .txt",
    ];

    // Act / Assert
    for name in reserved {
        assert_eq!(
            validate_windows_component(name),
            Err(WindowsNameError::ReservedDeviceName),
            "expected reserved rejection for {name}"
        );
    }
}

#[test]
fn given_windows_unsafe_paths_when_validated_then_ads_traversal_unc_and_trailing_chars_fail() {
    // Arrange
    use super::windows_name::{validate_windows_relative_path, WindowsNameError};
    let cases = [
        ("", WindowsNameError::Empty),
        (r"\\?\C:\file.txt", WindowsNameError::UncOrDevicePrefix),
        (r"\\.\NUL", WindowsNameError::UncOrDevicePrefix),
        (r"\\server\share\a.txt", WindowsNameError::UncOrDevicePrefix),
        ("//server/share/a.txt", WindowsNameError::UncOrDevicePrefix),
        ("/etc/passwd", WindowsNameError::UncOrDevicePrefix),
        ("C:file.txt", WindowsNameError::UncOrDevicePrefix),
        ("C:/file.txt", WindowsNameError::UncOrDevicePrefix),
        (
            "file.txt:Zone.Identifier",
            WindowsNameError::AlternateDataStream,
        ),
        ("sub/file.txt:ads", WindowsNameError::AlternateDataStream),
        ("../escape.txt", WindowsNameError::TraversalComponent),
        ("sub/../escape.txt", WindowsNameError::TraversalComponent),
        ("./file.txt", WindowsNameError::TraversalComponent),
        (r"sub\file.txt", WindowsNameError::TraversalComponent),
        ("trailing.", WindowsNameError::TrailingDotOrSpace),
        ("trailing ", WindowsNameError::TrailingDotOrSpace),
        ("bad<name>.txt", WindowsNameError::ForbiddenCharacter),
        ("bad*name.txt", WindowsNameError::ForbiddenCharacter),
        ("ctrl\u{07}name.txt", WindowsNameError::ControlCharacter),
        ("a//b.txt", WindowsNameError::Empty),
    ];

    // Act / Assert
    for (input, expected) in cases {
        assert_eq!(
            validate_windows_relative_path(input),
            Err(expected),
            "unexpected result for {input:?}"
        );
    }
}

#[test]
fn given_windows_unicode_and_utf16_length_boundaries_when_validated_then_255_passes_and_256_fails()
{
    // Arrange
    use super::windows_name::{
        validate_windows_component, validate_windows_relative_path, WindowsNameError,
    };
    let exact_255 = "a".repeat(255);
    let over_256 = "a".repeat(256);
    // Surrogate-pair emoji takes 2 UTF-16 code units each (128 * 2 = 256 > 255).
    let emoji_over = "\u{1F600}".repeat(128);
    let valid_unicode = "отчёт/данные-2026.txt";

    // Act / Assert
    assert!(validate_windows_component(&exact_255).is_ok());
    assert_eq!(
        validate_windows_component(&over_256),
        Err(WindowsNameError::TooLongUtf16)
    );
    assert_eq!(
        validate_windows_component(&emoji_over),
        Err(WindowsNameError::TooLongUtf16)
    );
    assert_eq!(
        validate_windows_relative_path(valid_unicode).unwrap(),
        vec!["отчёт", "данные-2026.txt"]
    );
}

#[test]
fn given_windows_batch_names_when_case_insensitive_collision_occurs_then_rejected() {
    // Arrange
    use super::windows_name::{detect_case_insensitive_collisions, WindowsNameError};

    // Act / Assert
    assert!(detect_case_insensitive_collisions(&["a/one.txt", "a/two.txt"]).is_ok());
    assert_eq!(
        detect_case_insensitive_collisions(&["Docs/Report.txt", "docs/report.txt"]),
        Err(WindowsNameError::CaseInsensitiveCollision)
    );
}

#[test]
fn given_diagnostic_report_when_built_with_receive_dir_then_json_and_human_output_are_structured() {
    // Arrange
    let dir = tempfile::tempdir().unwrap();

    // Act
    let report = crate::diagnostics::build_diagnostic_report(Some(dir.path()));
    let json = serde_json::to_string(&report).unwrap();
    let human = crate::diagnostics::format_human_report(&report);

    // Assert
    assert!(!report.lan_eligible);
    assert_eq!(report.capabilities.len(), CapabilityKind::ALL.len());
    let check = report.receive_dir_check.as_ref().unwrap();
    assert!(check.pinned);
    assert_eq!(
        check.safe_publication_supported,
        cfg!(any(target_os = "linux", target_os = "windows"))
    );
    assert!(json.contains("\"lan_eligible\":false"));
    assert!(human.contains("rquickshare-lan-diag"));
}

#[cfg(target_os = "linux")]
mod linux_parity {
    use super::*;
    use std::fs;
    use std::io::Read;
    use std::os::unix::fs::symlink;

    use crate::file_source::{OpenedSelection, SelectionLimits};
    use crate::receive::ReceivePolicy;
    use crate::service::native_settings::{
        CardMode, DirectoryIntent, Edit, Source, Store, StoreError,
    };
    use crate::service::{ControlAction, Coordinator, Lifecycle, Limits, Phase};

    #[test]
    fn given_linux_receive_root_when_opening_members_then_ordinary_file_succeeds_and_escapes_fail()
    {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("hello.txt"), b"payload").unwrap();
        fs::write(outside.path().join("outside.txt"), b"outside").unwrap();
        symlink(
            outside.path().join("outside.txt"),
            dir.path().join("escape.txt"),
        )
        .unwrap();
        let policy = ReceivePolicy::new(Some(dir.path().to_path_buf()));
        let root = policy.snapshot().pin().unwrap();

        // Act
        let mut file = root.open_received_member("hello.txt").unwrap();
        let mut content = String::new();
        file.read_to_string(&mut content).unwrap();
        let symlink_result = root.open_received_member("escape.txt");
        let traversal_result = root.open_received_member("../outside.txt");

        // Assert
        assert!(root.supports_safe_publication());
        assert_eq!(root.display_path(), dir.path());
        assert_eq!(content, "payload");
        assert!(symlink_result.is_err());
        assert!(traversal_result.is_err());
    }

    #[test]
    fn given_linux_send_selection_when_source_path_is_replaced_then_held_authority_reads_original_bytes(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let payload_path = dir.path().join("sample.bin");
        let empty_path = dir.path().join("empty.bin");
        let original = b"0123456789abcdef-original-held-authority";
        fs::write(&payload_path, original).unwrap();
        fs::write(&empty_path, b"").unwrap();

        let selection = OpenedSelection::acquire(
            &[payload_path.clone(), empty_path.clone()],
            SelectionLimits::default(),
        )
        .unwrap();

        // Replace the on-disk path with different content after acquisition.
        fs::remove_file(&payload_path).unwrap();
        fs::write(&payload_path, b"REPLACED-CONTENT-MUST-NOT-BE-READ").unwrap();

        // Act
        let files = selection.files();
        let sample = files
            .iter()
            .find(|entry| entry.relative_name() == "sample.bin")
            .unwrap();
        let empty = files
            .iter()
            .find(|entry| entry.relative_name() == "empty.bin")
            .unwrap();

        let mut head = [0u8; 16];
        let head_read = SendSourceFileContract::read_chunk_at(sample, 0, &mut head).unwrap();
        let mut tail = [0u8; 32];
        let tail_read = sample.read_chunk_at(16, &mut tail).unwrap();
        let mut at_eof = [0u8; 8];
        let eof_read = sample.read_chunk_at(sample.size(), &mut at_eof).unwrap();
        let mut empty_buf = [0u8; 8];
        let empty_read = empty.read_chunk_at(0, &mut empty_buf).unwrap();

        // Assert
        assert!(selection.supports_held_read_authority());
        assert_eq!(selection.total_bytes(), original.len() as u64);
        assert_eq!(sample.size(), original.len() as u64);
        assert_eq!(sample.memory_bytes(), 0);
        assert_eq!(&head[..head_read], &original[..16]);
        assert_eq!(&tail[..tail_read], &original[16..]);
        assert_eq!(eof_read, 0);
        assert_eq!(empty.size(), 0);
        assert_eq!(empty_read, 0);
    }

    #[test]
    fn given_symlink_root_when_acquiring_linux_send_selection_then_acquisition_is_rejected() {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let target = dir.path().join("target.txt");
        let link = dir.path().join("link.txt");
        fs::write(&target, b"data").unwrap();
        symlink(&target, &link).unwrap();

        // Act
        let result = OpenedSelection::acquire(&[link], SelectionLimits::default());

        // Assert
        assert!(result.is_err());
    }

    #[test]
    fn given_linux_settings_store_when_saving_valid_and_stale_edits_then_cas_conflict_is_rejected_without_corrupting_saved_state(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let store = Store::new(dir.path().join("native"), dir.path().join("legacy.json"));
        let initial = store.load_snapshot().unwrap();
        assert_eq!(initial.source, Source::Defaults);

        // Act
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
        let reloaded = store.load_snapshot().unwrap();

        // Assert
        assert_eq!(saved.source, Source::Native);
        assert_eq!(saved.base.revision, 1);
        assert!(matches!(conflict, Err(StoreError::Conflict)));
        assert_eq!(reloaded.source, Source::Native);
        assert_eq!(reloaded.base.revision, 1);
        assert_eq!(reloaded.values.as_ref().unwrap().visibility, 2);
        assert_eq!(reloaded.values.as_ref().unwrap().port, Some(12345));
    }

    #[test]
    fn given_linux_service_owner_when_stale_consent_event_loss_and_cancel_occur_then_invariants_and_shutdown_hold(
    ) {
        // Arrange
        let mut owner = Coordinator::new(42, Limits::default()).unwrap();
        let client = owner.connect_client().unwrap();
        let disconnected = owner.connect_client().unwrap();
        owner
            .submit_command(OwnerCommand::Disconnect {
                client: disconnected,
            })
            .unwrap();

        let transfer = owner.register_inbound().unwrap();
        owner.observe(transfer, Phase::AwaitingConsent).unwrap();
        let snap = owner.authoritative_snapshot(client).unwrap();
        let consent_rev = snap
            .transfers
            .iter()
            .find(|t| t.id == transfer)
            .and_then(|t| t.consent_revision)
            .unwrap();

        // Act / Assert: disconnected client is rejected.
        assert_eq!(
            owner.authoritative_snapshot(disconnected),
            Err(OwnerError::UnknownClient)
        );

        // Act / Assert: wrong consent revision is rejected as stale.
        assert_eq!(
            owner.submit_command(OwnerCommand::RespondConsent {
                client,
                transfer,
                consent_revision: consent_rev + 1,
                accept: true,
            }),
            Err(OwnerError::StaleConsent)
        );

        // Act / Assert: event loss blocks consent while keeping authoritative snapshot readable.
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

        // Act / Assert: cancellation succeeds during desync and double-ack is rejected as stale.
        owner
            .submit_command(OwnerCommand::CancelTransfer { client, transfer })
            .unwrap();
        let intent = owner.next_pending_control().unwrap();
        assert_eq!(intent.action, ControlAction::Cancel);
        owner.acknowledge_pending_control(intent).unwrap();
        assert_eq!(
            owner.acknowledge_pending_control(intent),
            Err(OwnerError::StaleControl)
        );

        // Act / Assert: terminal observation allows clean shutdown drain.
        owner.observe(transfer, Phase::Cancelled).unwrap();
        owner.submit_command(OwnerCommand::BeginShutdown).unwrap();
        owner.submit_command(OwnerCommand::FinishShutdown).unwrap();
        let final_snap = owner.authoritative_snapshot(client).unwrap();
        assert_eq!(final_snap.lifecycle, Lifecycle::Stopped);
    }

    #[test]
    fn given_linux_settings_store_when_saving_visibility_then_fresh_and_idempotent_replay_semantics_hold(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let store = Store::new(dir.path().join("native"), dir.path().join("legacy.json"));
        let initial = store.load_snapshot().unwrap();
        let request = "0123456789abcdef0123456789abcdef".to_owned();

        // Act
        let (saved, first_fresh) = store
            .save_visibility(initial.base.clone(), request.clone(), 2)
            .unwrap();
        let (replayed, replay_fresh) = store
            .save_visibility(initial.base.clone(), request, 2)
            .unwrap();
        let stale_conflict =
            store.save_visibility(initial.base, "fedcba9876543210fedcba9876543210".into(), 0);

        // Assert
        assert!(first_fresh);
        assert!(!replay_fresh);
        assert_eq!(saved.base.revision, 1);
        assert_eq!(replayed.base.revision, 1);
        assert_eq!(saved.values.as_ref().unwrap().visibility, 2);
        assert!(matches!(stale_conflict, Err(StoreError::Conflict)));
    }

    #[test]
    fn given_linux_native_runtime_when_capabilities_are_queried_then_target_defaults_match_build_features(
    ) {
        // Arrange
        let core = crate::RQS::new(crate::Visibility::Invisible, None, None);
        let runtime =
            crate::service::runtime::NativeRuntime::new(99, Limits::default(), core).unwrap();

        // Act
        let caps = runtime.capabilities();

        // Assert
        assert!(caps.lan_eligible());
        assert!(caps.can_admit_file_receive());
        assert!(caps.can_admit_file_send());
        if cfg!(feature = "experimental") {
            assert!(caps
                .status(CapabilityKind::BluetoothDiscovery)
                .is_available());
            assert!(caps
                .status(CapabilityKind::BluetoothTransport)
                .is_available());
        } else {
            assert_eq!(
                caps.status(CapabilityKind::BluetoothDiscovery),
                CapabilityResolution::Unavailable(UnavailableReason::NotBuilt)
            );
            assert_eq!(
                caps.status(CapabilityKind::BluetoothTransport),
                CapabilityResolution::Unavailable(UnavailableReason::NotBuilt)
            );
        }
    }
}

#[test]
fn given_current_target_capabilities_when_queried_then_safe_storage_matches_platform_support() {
    // Arrange
    let caps = CapabilitySet::for_current_target();
    let expected_storage = cfg!(any(target_os = "linux", target_os = "windows"));

    // Act
    let receive_ready = caps.can_admit_file_receive();
    let send_ready = caps.can_admit_file_send();

    // Assert
    assert_eq!(receive_ready, expected_storage);
    assert_eq!(send_ready, expected_storage);
    if expected_storage {
        assert_eq!(
            caps.status(CapabilityKind::SafeReceiveStorage),
            CapabilityResolution::Available
        );
        assert_eq!(
            caps.status(CapabilityKind::SafeSendSource),
            CapabilityResolution::Available
        );
    } else {
        assert_eq!(
            caps.status(CapabilityKind::SafeReceiveStorage),
            CapabilityResolution::Unavailable(UnavailableReason::UnsupportedOs)
        );
        assert_eq!(
            caps.status(CapabilityKind::SafeSendSource),
            CapabilityResolution::Unavailable(UnavailableReason::UnsupportedOs)
        );
    }
}

#[test]
fn given_local_dos_drive_paths_when_classified_then_drive_letter_is_returned() {
    // Arrange
    use super::windows_name::local_dos_drive_letter;
    let cases = [
        ("\\\\?\\C:\\Temp", b'C'),
        ("C:\\Temp", b'C'),
        ("\\\\?\\d:\\data\\", b'd'),
    ];

    // Act / Assert
    for (path, letter) in cases {
        assert_eq!(local_dos_drive_letter(path), Some(letter), "{path:?}");
    }
}

#[test]
fn given_unc_device_volume_guid_or_malformed_paths_when_classified_then_rejected() {
    // Arrange
    use super::windows_name::local_dos_drive_letter;
    let cases = [
        "\\\\?\\UNC\\server\\share",
        "\\\\server\\share",
        "\\\\.\\C:",
        "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\Temp",
        "\\\\?\\GLOBALROOT\\Device\\HarddiskVolume1",
        "C:",
        "C:Temp",
        "",
        "\\Temp",
    ];

    // Act / Assert
    for path in cases {
        assert_eq!(local_dos_drive_letter(path), None, "{path:?}");
    }
}
