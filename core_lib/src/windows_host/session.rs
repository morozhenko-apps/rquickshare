//! Single-owner per-user host session controller over Stage 2 capabilities.
//!
//! Enforces:
//! - UI disconnect/restart never terminates active transfers.
//! - Host restart starts with a fresh `host_instance_id` and zero unconfirmed transfers.
//! - Bounded per-subscriber event queues with explicit `SnapshotRequired` backpressure.
//! - Request correlation and per-session duplicate `request_id` deduplication.

use std::collections::{BTreeMap, HashMap, VecDeque};
use std::sync::{Arc, Mutex};

use tokio::io::{AsyncRead, AsyncWrite};

use crate::platform::capabilities::{CapabilityKind, CapabilityResolution, CapabilitySet};
use crate::windows_host::protocol::{
    read_frame, write_frame, CapabilitySummary, ClientCommand, ClientMessage, FramingError,
    HostEvent, HostMessage, IpcErrorCode, ResponsePayload, TransferDirection, TransferState,
    TransferSummary, VisibilityDto, MAX_CLIENT_NAME_BYTES, MAX_EVENT_QUEUE_LEN,
    MAX_REQUEST_ID_BYTES, MAX_TRANSFER_ID_BYTES, PROTOCOL_MAJOR, PROTOCOL_MINOR,
};

const MAX_DEDUP_REQUESTS_PER_SESSION: usize = 64;
// Preserve terminal IDs for the entire evaluation host lifetime. Exhaustion
// fails closed instead of allowing an old command to target a reused ID.
const MAX_EVALUATION_TRANSFERS: usize = 32;

#[derive(Debug)]
struct ClientSession {
    handshaken: bool,
    events: VecDeque<(u64, HostEvent)>,
    dedup_order: VecDeque<String>,
    dedup_responses: HashMap<String, ResponsePayload>,
}

impl ClientSession {
    fn new() -> Self {
        Self {
            handshaken: false,
            events: VecDeque::new(),
            dedup_order: VecDeque::new(),
            dedup_responses: HashMap::new(),
        }
    }

    fn push_event(&mut self, seq: u64, event: HostEvent) {
        if self.events.len() >= MAX_EVENT_QUEUE_LEN {
            self.events.clear();
            self.events
                .push_back((seq, HostEvent::SnapshotRequired { latest_seq: seq }));
        } else {
            self.events.push_back((seq, event));
        }
    }

    fn record_response(&mut self, request_id: String, payload: ResponsePayload) {
        if self.dedup_responses.contains_key(&request_id) {
            return;
        }
        if self.dedup_order.len() >= MAX_DEDUP_REQUESTS_PER_SESSION {
            if let Some(evicted) = self.dedup_order.pop_front() {
                self.dedup_responses.remove(&evicted);
            }
        }
        self.dedup_order.push_back(request_id.clone());
        self.dedup_responses.insert(request_id, payload);
    }
}

#[derive(Debug)]
pub struct HostController {
    host_instance_id: String,
    visibility: VisibilityDto,
    transfers: BTreeMap<String, TransferSummary>,
    event_seq: u64,
    next_session_id: u64,
    sessions: HashMap<u64, ClientSession>,
    shutdown_requested: bool,
    capabilities: Vec<CapabilitySummary>,
}

impl Default for HostController {
    fn default() -> Self {
        Self::new()
    }
}

impl HostController {
    pub fn new() -> Self {
        let caps = CapabilitySet::unprobed_for_current_target();
        let capabilities = CapabilityKind::ALL
            .iter()
            .map(|kind| match caps.status(*kind) {
                CapabilityResolution::Available => CapabilitySummary {
                    capability: format!("{kind:?}"),
                    available: true,
                    unavailable_reason: None,
                },
                CapabilityResolution::Unavailable(reason) => CapabilitySummary {
                    capability: format!("{kind:?}"),
                    available: false,
                    unavailable_reason: Some(format!("{reason:?}")),
                },
            })
            .collect();

        Self {
            host_instance_id: generate_instance_id(),
            visibility: VisibilityDto::Invisible,
            transfers: BTreeMap::new(),
            event_seq: 0,
            next_session_id: 1,
            sessions: HashMap::new(),
            shutdown_requested: false,
            capabilities,
        }
    }

    pub fn host_instance_id(&self) -> &str {
        &self.host_instance_id
    }

    pub fn is_shutdown_requested(&self) -> bool {
        self.shutdown_requested
    }

    pub fn connect_client(&mut self) -> u64 {
        let id = self.next_session_id;
        self.next_session_id = self.next_session_id.saturating_add(1);
        self.sessions.insert(id, ClientSession::new());
        id
    }

    /// Disconnecting a UI client removes only its subscription queue; active
    /// transfers remain owned and alive in the host.
    pub fn disconnect_client(&mut self, session_id: u64) {
        self.sessions.remove(&session_id);
    }

    pub fn drain_events(&mut self, session_id: u64) -> Vec<HostMessage> {
        let Some(session) = self.sessions.get_mut(&session_id) else {
            return Vec::new();
        };
        session
            .events
            .drain(..)
            .map(|(seq, event)| HostMessage::Event { seq, event })
            .collect()
    }

    pub fn active_transfers(&self) -> Vec<TransferSummary> {
        self.transfers
            .values()
            .filter(|t| {
                matches!(
                    t.state,
                    TransferState::AwaitingConsent | TransferState::Active
                )
            })
            .cloned()
            .collect()
    }

    fn broadcast_event(&mut self, event: HostEvent) {
        self.event_seq = self.event_seq.saturating_add(1);
        let seq = self.event_seq;
        for session in self.sessions.values_mut() {
            if session.handshaken {
                session.push_event(seq, event.clone());
            }
        }
    }

    pub fn handle_message(&mut self, session_id: u64, msg: ClientMessage) -> HostMessage {
        let request_id = msg.request_id;
        if request_id.is_empty() || request_id.len() > MAX_REQUEST_ID_BYTES {
            return HostMessage::Response {
                request_id,
                payload: ResponsePayload::Error {
                    code: IpcErrorCode::InvalidRequest,
                    message: "requestId must be 1..=128 bytes".to_owned(),
                },
            };
        }

        if let Some(expected) = &msg.expected_host_instance_id {
            if expected != &self.host_instance_id {
                return HostMessage::Response {
                    request_id,
                    payload: ResponsePayload::Error {
                        code: IpcErrorCode::StaleHostInstance,
                        message: "host instance restarted; reconnect and fetch a fresh snapshot"
                            .to_owned(),
                    },
                };
            }
        }

        let Some(session) = self.sessions.get(&session_id) else {
            return HostMessage::Response {
                request_id,
                payload: ResponsePayload::Error {
                    code: IpcErrorCode::InvalidState,
                    message: "unknown client session".to_owned(),
                },
            };
        };

        if let Some(cached) = session.dedup_responses.get(&request_id).cloned() {
            return HostMessage::Response {
                request_id,
                payload: cached,
            };
        }

        let handshaken = session.handshaken;
        if !handshaken && !matches!(msg.command, ClientCommand::Hello { .. }) {
            return HostMessage::Response {
                request_id,
                payload: ResponsePayload::Error {
                    code: IpcErrorCode::HandshakeRequired,
                    message: "Hello handshake must succeed before sending commands".to_owned(),
                },
            };
        }

        if self.shutdown_requested && !matches!(msg.command, ClientCommand::ShutdownHost) {
            return HostMessage::Response {
                request_id,
                payload: ResponsePayload::Error {
                    code: IpcErrorCode::ShuttingDown,
                    message: "host is shutting down".to_owned(),
                },
            };
        }

        let payload = self.execute_command(session_id, msg.command);
        if let Some(session) = self.sessions.get_mut(&session_id) {
            session.record_response(request_id.clone(), payload.clone());
        }
        HostMessage::Response {
            request_id,
            payload,
        }
    }

    fn execute_command(&mut self, session_id: u64, command: ClientCommand) -> ResponsePayload {
        match command {
            ClientCommand::Hello {
                protocol_major,
                protocol_minor: _,
                client_name,
            } => {
                if client_name.is_empty() || client_name.len() > MAX_CLIENT_NAME_BYTES {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidRequest,
                        message: "clientName must be 1..=128 bytes".to_owned(),
                    };
                }
                if protocol_major != PROTOCOL_MAJOR {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::IncompatibleVersion,
                        message: format!(
                            "unsupported protocolMajor {protocol_major}; expected {PROTOCOL_MAJOR}"
                        ),
                    };
                }
                if let Some(session) = self.sessions.get_mut(&session_id) {
                    session.handshaken = true;
                }
                ResponsePayload::HelloAck {
                    protocol_major: PROTOCOL_MAJOR,
                    protocol_minor: PROTOCOL_MINOR,
                    host_instance_id: self.host_instance_id.clone(),
                    capabilities: self.capabilities.clone(),
                }
            }
            ClientCommand::GetSnapshot => ResponsePayload::Snapshot {
                host_instance_id: self.host_instance_id.clone(),
                visibility: self.visibility,
                active_transfers: self.active_transfers(),
                event_seq: self.event_seq,
            },
            ClientCommand::SetVisibility { visibility } => {
                self.visibility = visibility;
                self.broadcast_event(HostEvent::VisibilityChanged { visibility });
                ResponsePayload::Ack { ok: true }
            }
            ClientCommand::StartSend {
                transfer_id,
                file_count,
                total_bytes,
            } => {
                if transfer_id.is_empty()
                    || transfer_id.len() > MAX_TRANSFER_ID_BYTES
                    || file_count == 0
                {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidRequest,
                        message: "transferId must be non-empty and fileCount > 0".to_owned(),
                    };
                }
                if self.transfers.contains_key(&transfer_id) {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidState,
                        message: "transferId already exists".to_owned(),
                    };
                }
                if self.transfers.len() >= MAX_EVALUATION_TRANSFERS {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidState,
                        message: "Evaluation transfer capacity exhausted".to_owned(),
                    };
                }
                let summary = TransferSummary {
                    transfer_id: transfer_id.clone(),
                    direction: TransferDirection::Outbound,
                    state: TransferState::Active,
                    file_count,
                    total_bytes,
                };
                self.transfers.insert(transfer_id, summary.clone());
                self.broadcast_event(HostEvent::TransferUpdated { transfer: summary });
                ResponsePayload::Ack { ok: true }
            }
            ClientCommand::RegisterInbound {
                transfer_id,
                file_count,
                total_bytes,
            } => {
                if transfer_id.is_empty()
                    || transfer_id.len() > MAX_TRANSFER_ID_BYTES
                    || file_count == 0
                {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidRequest,
                        message: "transferId must be non-empty and fileCount > 0".to_owned(),
                    };
                }
                if self.transfers.contains_key(&transfer_id) {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidState,
                        message: "transferId already exists".to_owned(),
                    };
                }
                if self.transfers.len() >= MAX_EVALUATION_TRANSFERS {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidState,
                        message: "Evaluation transfer capacity exhausted".to_owned(),
                    };
                }
                let summary = TransferSummary {
                    transfer_id: transfer_id.clone(),
                    direction: TransferDirection::Inbound,
                    state: TransferState::AwaitingConsent,
                    file_count,
                    total_bytes,
                };
                self.transfers.insert(transfer_id, summary.clone());
                self.broadcast_event(HostEvent::TransferUpdated { transfer: summary });
                ResponsePayload::Ack { ok: true }
            }
            ClientCommand::RespondConsent {
                transfer_id,
                accept,
            } => {
                let Some(entry) = self.transfers.get_mut(&transfer_id) else {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::NotFound,
                        message: "unknown transferId".to_owned(),
                    };
                };
                if entry.state != TransferState::AwaitingConsent {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidState,
                        message: "transfer is not awaiting consent".to_owned(),
                    };
                }
                entry.state = if accept {
                    TransferState::Active
                } else {
                    TransferState::Rejected
                };
                let updated = entry.clone();
                self.broadcast_event(HostEvent::TransferUpdated { transfer: updated });
                ResponsePayload::Ack { ok: true }
            }
            ClientCommand::CancelTransfer { transfer_id } => {
                let Some(entry) = self.transfers.get_mut(&transfer_id) else {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::NotFound,
                        message: "unknown transferId".to_owned(),
                    };
                };
                if !matches!(
                    entry.state,
                    TransferState::Active | TransferState::AwaitingConsent
                ) {
                    return ResponsePayload::Error {
                        code: IpcErrorCode::InvalidState,
                        message: "transfer is already terminal".to_owned(),
                    };
                }
                entry.state = TransferState::Cancelled;
                let updated = entry.clone();
                self.broadcast_event(HostEvent::TransferUpdated { transfer: updated });
                ResponsePayload::Ack { ok: true }
            }
            ClientCommand::ShutdownHost => {
                if !self.shutdown_requested {
                    self.shutdown_requested = true;
                    self.broadcast_event(HostEvent::HostShuttingDown);
                }
                ResponsePayload::Ack { ok: true }
            }
        }
    }
}

/// Serves one framed IPC connection against a shared `HostController`.
/// On client EOF, disconnects only the client session without cancelling transfers.
pub async fn serve_connection<S>(
    controller: Arc<Mutex<HostController>>,
    mut stream: S,
) -> Result<(), FramingError>
where
    S: AsyncRead + AsyncWrite + Unpin,
{
    let session_id = {
        let mut guard = controller.lock().expect("host controller lock");
        guard.connect_client()
    };

    let result = async {
        while let Some(msg) = read_frame::<_, ClientMessage>(&mut stream).await? {
            let (response, events, shutting_down) = {
                let mut guard = controller.lock().expect("host controller lock");
                let response = guard.handle_message(session_id, msg);
                let events = guard.drain_events(session_id);
                let shutting_down = guard.is_shutdown_requested();
                (response, events, shutting_down)
            };
            write_frame(&mut stream, &response).await?;
            for event in events {
                write_frame(&mut stream, &event).await?;
            }
            if shutting_down {
                break;
            }
        }
        Ok(())
    }
    .await;

    if let Ok(mut guard) = controller.lock() {
        guard.disconnect_client(session_id);
    }
    result
}

fn generate_instance_id() -> String {
    let mut bytes = [0u8; 16];
    rand::RngCore::fill_bytes(&mut rand::rng(), &mut bytes);
    hex::encode(bytes)
}
