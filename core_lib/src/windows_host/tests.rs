//! Portable unit tests for Stage 4A evaluation IPC framing and host session invariants.

use std::sync::{Arc, Mutex};

use tokio::io::AsyncWriteExt;

use crate::windows_host::protocol::{
    decode_frame, encode_frame, read_frame, write_frame, ClientCommand, ClientMessage,
    FramingError, HostEvent, HostMessage, IpcErrorCode, ResponsePayload, TransferState,
    VisibilityDto, MAX_EVENT_QUEUE_LEN, MAX_IPC_FRAME_BYTES, PROTOCOL_MAJOR, PROTOCOL_MINOR,
};
use crate::windows_host::session::{serve_connection, HostController};

fn hello_msg(req_id: &str, major: u16) -> ClientMessage {
    ClientMessage {
        request_id: req_id.to_owned(),
        expected_host_instance_id: None,
        command: ClientCommand::Hello {
            protocol_major: major,
            protocol_minor: PROTOCOL_MINOR,
            client_name: "winui-eval-client".to_owned(),
        },
    }
}

#[test]
fn given_ipc_frames_when_encoded_and_decoded_then_bounds_camel_case_and_unknown_fields_enforced() {
    // Arrange
    let msg = hello_msg("req-1", PROTOCOL_MAJOR);

    // Act
    let encoded = encode_frame(&msg).unwrap();
    let json_text = std::str::from_utf8(&encoded[4..]).unwrap();
    let decoded: ClientMessage = decode_frame(&encoded).unwrap();

    // Zero-length, oversized, truncated, malformed, and unknown-field frames.
    let zero_err = decode_frame::<ClientMessage>(&0u32.to_le_bytes());
    let oversized_err =
        decode_frame::<ClientMessage>(&((MAX_IPC_FRAME_BYTES as u32) + 1).to_le_bytes());
    let truncated_err = decode_frame::<ClientMessage>(&encoded[..encoded.len() - 1]);
    let malformed_payload = b"{not-json";
    let mut malformed_frame = (malformed_payload.len() as u32).to_le_bytes().to_vec();
    malformed_frame.extend_from_slice(malformed_payload);
    let malformed_err = decode_frame::<ClientMessage>(&malformed_frame);

    let unknown_payload = br#"{"requestId":"r","extraField":1,"command":{"type":"getSnapshot"}}"#;
    let mut unknown_frame = (unknown_payload.len() as u32).to_le_bytes().to_vec();
    unknown_frame.extend_from_slice(unknown_payload);
    let unknown_err = decode_frame::<ClientMessage>(&unknown_frame);

    // Assert
    assert_eq!(decoded, msg);
    assert!(json_text.contains("\"requestId\":\"req-1\""));
    assert!(json_text.contains("\"protocolMajor\":1"));
    assert!(json_text.contains("\"clientName\":\"winui-eval-client\""));
    assert!(matches!(zero_err, Err(FramingError::EmptyFrame)));
    assert!(matches!(
        oversized_err,
        Err(FramingError::FrameTooLarge { .. })
    ));
    assert!(matches!(truncated_err, Err(FramingError::Truncated)));
    assert!(matches!(malformed_err, Err(FramingError::MalformedJson(_))));
    assert!(matches!(unknown_err, Err(FramingError::MalformedJson(_))));
}

#[test]
fn given_version_mismatch_or_missing_handshake_when_handling_message_then_rejected_fail_closed() {
    // Arrange
    let mut controller = HostController::new();
    let session = controller.connect_client();

    // Act
    let pre_hello = controller.handle_message(
        session,
        ClientMessage {
            request_id: "r1".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::GetSnapshot,
        },
    );
    let bad_major = controller.handle_message(session, hello_msg("r2", PROTOCOL_MAJOR + 1));
    let good_hello = controller.handle_message(session, hello_msg("r3", PROTOCOL_MAJOR));

    // Assert
    assert!(matches!(
        pre_hello,
        HostMessage::Response {
            payload: ResponsePayload::Error {
                code: IpcErrorCode::HandshakeRequired,
                ..
            },
            ..
        }
    ));
    assert!(matches!(
        bad_major,
        HostMessage::Response {
            payload: ResponsePayload::Error {
                code: IpcErrorCode::IncompatibleVersion,
                ..
            },
            ..
        }
    ));
    assert!(matches!(
        good_hello,
        HostMessage::Response {
            payload: ResponsePayload::HelloAck {
                protocol_major: PROTOCOL_MAJOR,
                protocol_minor: PROTOCOL_MINOR,
                ..
            },
            ..
        }
    ));
}

#[test]
fn given_duplicate_request_id_when_replayed_then_response_is_deduplicated_without_double_effect() {
    // Arrange
    let mut controller = HostController::new();
    let session = controller.connect_client();
    let _ = controller.handle_message(session, hello_msg("h1", PROTOCOL_MAJOR));
    let start_cmd = ClientMessage {
        request_id: "dup-req-42".to_owned(),
        expected_host_instance_id: Some(controller.host_instance_id().to_owned()),
        command: ClientCommand::StartSend {
            transfer_id: "tx-dedup".to_owned(),
            file_count: 2,
            total_bytes: 1024,
        },
    };

    // Act
    let first = controller.handle_message(session, start_cmd.clone());
    let events_after_first = controller.drain_events(session);
    let second = controller.handle_message(session, start_cmd);
    let events_after_second = controller.drain_events(session);

    // Assert
    assert_eq!(first, second);
    assert!(matches!(
        first,
        HostMessage::Response {
            payload: ResponsePayload::Ack { ok: true },
            ..
        }
    ));
    assert_eq!(events_after_first.len(), 1);
    assert!(events_after_second.is_empty());
    assert_eq!(controller.active_transfers().len(), 1);
}

#[test]
fn given_slow_subscriber_when_event_queue_overflows_then_snapshot_required_is_emitted_bounded() {
    // Arrange
    let mut controller = HostController::new();
    let session = controller.connect_client();
    let _ = controller.handle_message(session, hello_msg("h1", PROTOCOL_MAJOR));

    // Act: emit more events than MAX_EVENT_QUEUE_LEN without draining.
    for i in 0..=(MAX_EVENT_QUEUE_LEN + 5) {
        let vis = if i % 2 == 0 {
            VisibilityDto::Visible
        } else {
            VisibilityDto::Invisible
        };
        let _ = controller.handle_message(
            session,
            ClientMessage {
                request_id: format!("vis-{i}"),
                expected_host_instance_id: None,
                command: ClientCommand::SetVisibility { visibility: vis },
            },
        );
    }
    let drained = controller.drain_events(session);

    // Assert
    assert!(drained.len() <= MAX_EVENT_QUEUE_LEN);
    assert!(drained.iter().any(|m| matches!(
        m,
        HostMessage::Event {
            event: HostEvent::SnapshotRequired { .. },
            ..
        }
    )));
}

#[tokio::test]
async fn given_active_transfer_when_ui_disconnects_and_reconnects_then_transfer_survives_and_snapshot_recovers(
) {
    // Arrange
    let controller = Arc::new(Mutex::new(HostController::new()));

    // Act: Client 1 connects, starts a transfer, and drops its stream (UI closed).
    let (mut client1, server1) = tokio::io::duplex(8192);
    let srv1 = tokio::spawn(serve_connection(controller.clone(), server1));
    write_frame(&mut client1, &hello_msg("c1-hello", PROTOCOL_MAJOR))
        .await
        .unwrap();
    let ack1: HostMessage = read_frame(&mut client1).await.unwrap().unwrap();
    let host_id = match ack1 {
        HostMessage::Response {
            payload: ResponsePayload::HelloAck {
                host_instance_id, ..
            },
            ..
        } => host_instance_id,
        other => panic!("expected HelloAck, got {other:?}"),
    };

    write_frame(
        &mut client1,
        &ClientMessage {
            request_id: "c1-send".to_owned(),
            expected_host_instance_id: Some(host_id.clone()),
            command: ClientCommand::StartSend {
                transfer_id: "tx-persist".to_owned(),
                file_count: 3,
                total_bytes: 4096,
            },
        },
    )
    .await
    .unwrap();
    let _: HostMessage = read_frame(&mut client1).await.unwrap().unwrap();
    let _: HostMessage = read_frame(&mut client1).await.unwrap().unwrap();
    client1.shutdown().await.unwrap();
    drop(client1);
    srv1.await.unwrap().unwrap();

    // Client 2 reconnects and requests Snapshot.
    let (mut client2, server2) = tokio::io::duplex(8192);
    let srv2 = tokio::spawn(serve_connection(controller.clone(), server2));
    write_frame(&mut client2, &hello_msg("c2-hello", PROTOCOL_MAJOR))
        .await
        .unwrap();
    let _: HostMessage = read_frame(&mut client2).await.unwrap().unwrap();

    write_frame(
        &mut client2,
        &ClientMessage {
            request_id: "c2-snap".to_owned(),
            expected_host_instance_id: Some(host_id),
            command: ClientCommand::GetSnapshot,
        },
    )
    .await
    .unwrap();
    let snap: HostMessage = read_frame(&mut client2).await.unwrap().unwrap();
    client2.shutdown().await.unwrap();
    drop(client2);
    srv2.await.unwrap().unwrap();

    // Assert
    match snap {
        HostMessage::Response {
            payload: ResponsePayload::Snapshot {
                active_transfers, ..
            },
            ..
        } => {
            assert_eq!(active_transfers.len(), 1);
            assert_eq!(active_transfers[0].transfer_id, "tx-persist");
            assert_eq!(active_transfers[0].state, TransferState::Active);
            assert_eq!(active_transfers[0].file_count, 3);
            assert_eq!(active_transfers[0].total_bytes, 4096);
        }
        other => panic!("expected Snapshot, got {other:?}"),
    }
}

#[test]
fn given_host_restart_when_client_sends_stale_instance_id_then_rejected_and_no_unconfirmed_transfer_auto_resumes(
) {
    // Arrange: First host has an unconfirmed inbound transfer.
    let mut host1 = HostController::new();
    let s1 = host1.connect_client();
    let _ = host1.handle_message(s1, hello_msg("h1", PROTOCOL_MAJOR));
    let old_host_id = host1.host_instance_id().to_owned();
    let _ = host1.handle_message(
        s1,
        ClientMessage {
            request_id: "in-1".to_owned(),
            expected_host_instance_id: Some(old_host_id.clone()),
            command: ClientCommand::RegisterInbound {
                transfer_id: "tx-unconfirmed".to_owned(),
                file_count: 1,
                total_bytes: 99,
            },
        },
    );
    assert_eq!(host1.active_transfers().len(), 1);

    // Act: Host restarts as a fresh process instance.
    let mut host2 = HostController::new();
    let s2 = host2.connect_client();
    let _ = host2.handle_message(s2, hello_msg("h2", PROTOCOL_MAJOR));
    let stale_cmd = host2.handle_message(
        s2,
        ClientMessage {
            request_id: "consent-stale".to_owned(),
            expected_host_instance_id: Some(old_host_id),
            command: ClientCommand::RespondConsent {
                transfer_id: "tx-unconfirmed".to_owned(),
                accept: true,
            },
        },
    );
    let snap = host2.handle_message(
        s2,
        ClientMessage {
            request_id: "snap-fresh".to_owned(),
            expected_host_instance_id: Some(host2.host_instance_id().to_owned()),
            command: ClientCommand::GetSnapshot,
        },
    );

    // Assert
    assert_ne!(host1.host_instance_id(), host2.host_instance_id());
    assert!(matches!(
        stale_cmd,
        HostMessage::Response {
            payload: ResponsePayload::Error {
                code: IpcErrorCode::StaleHostInstance,
                ..
            },
            ..
        }
    ));
    assert!(matches!(
        snap,
        HostMessage::Response {
            payload: ResponsePayload::Snapshot { active_transfers, .. },
            ..
        } if active_transfers.is_empty()
    ));
}

#[test]
fn given_transfer_cancellation_and_repeated_shutdown_when_requested_then_clean_and_idempotent() {
    // Arrange
    let mut controller = HostController::new();
    let session = controller.connect_client();
    let _ = controller.handle_message(session, hello_msg("h1", PROTOCOL_MAJOR));
    let _ = controller.handle_message(
        session,
        ClientMessage {
            request_id: "r-in".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::RegisterInbound {
                transfer_id: "tx-cancel".to_owned(),
                file_count: 1,
                total_bytes: 100,
            },
        },
    );

    // Act
    let cancel_resp = controller.handle_message(
        session,
        ClientMessage {
            request_id: "r-cancel".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::CancelTransfer {
                transfer_id: "tx-cancel".to_owned(),
            },
        },
    );
    let shut1 = controller.handle_message(
        session,
        ClientMessage {
            request_id: "r-shut-1".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::ShutdownHost,
        },
    );
    let shut2 = controller.handle_message(
        session,
        ClientMessage {
            request_id: "r-shut-2".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::ShutdownHost,
        },
    );
    let post_shut = controller.handle_message(
        session,
        ClientMessage {
            request_id: "r-after".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::GetSnapshot,
        },
    );

    // Assert
    assert!(matches!(
        cancel_resp,
        HostMessage::Response {
            payload: ResponsePayload::Ack { ok: true },
            ..
        }
    ));
    assert!(controller.active_transfers().is_empty());
    assert!(matches!(
        shut1,
        HostMessage::Response {
            payload: ResponsePayload::Ack { ok: true },
            ..
        }
    ));
    assert!(matches!(
        shut2,
        HostMessage::Response {
            payload: ResponsePayload::Ack { ok: true },
            ..
        }
    ));
    assert!(matches!(
        post_shut,
        HostMessage::Response {
            payload: ResponsePayload::Error {
                code: IpcErrorCode::ShuttingDown,
                ..
            },
            ..
        }
    ));
    assert!(controller.is_shutdown_requested());
}
