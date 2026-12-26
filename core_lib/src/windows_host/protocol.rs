//! Evaluation length-prefixed JSON IPC protocol (pre-stabilization).
//!
//! Wire format: `u32` little-endian byte length followed by UTF-8 JSON bytes.
//! Designed for `serde` (Rust) and `System.Text.Json` (C#): camelCase fields,
//! explicit `type`/`kind` discriminators, and metadata/control messages only
//! (file payload bytes never cross IPC).

use std::fmt;
use std::io;

use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};

pub const PROTOCOL_MAJOR: u16 = 1;
pub const PROTOCOL_MINOR: u16 = 0;
pub const MAX_IPC_FRAME_BYTES: usize = 65_536;
pub const MAX_CLIENT_NAME_BYTES: usize = 128;
pub const MAX_REQUEST_ID_BYTES: usize = 128;
pub const MAX_TRANSFER_ID_BYTES: usize = 128;
pub const MAX_EVENT_QUEUE_LEN: usize = 64;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum VisibilityDto {
    Visible,
    Contacts,
    SelectedContacts,
    Invisible,
    Temporarily,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum TransferDirection {
    Outbound,
    Inbound,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum TransferState {
    AwaitingConsent,
    Active,
    Cancelled,
    Rejected,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TransferSummary {
    pub transfer_id: String,
    pub direction: TransferDirection,
    pub state: TransferState,
    pub file_count: usize,
    pub total_bytes: u64,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CapabilitySummary {
    pub capability: String,
    pub available: bool,
    pub unavailable_reason: Option<String>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum IpcErrorCode {
    InvalidRequest,
    HandshakeRequired,
    IncompatibleVersion,
    StaleHostInstance,
    NotFound,
    InvalidState,
    ShuttingDown,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ClientMessage {
    pub request_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_host_instance_id: Option<String>,
    pub command: ClientCommand,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "camelCase", deny_unknown_fields)]
pub enum ClientCommand {
    Hello {
        #[serde(rename = "protocolMajor")]
        protocol_major: u16,
        #[serde(rename = "protocolMinor")]
        protocol_minor: u16,
        #[serde(rename = "clientName")]
        client_name: String,
    },
    GetSnapshot,
    SetVisibility {
        visibility: VisibilityDto,
    },
    StartSend {
        #[serde(rename = "transferId")]
        transfer_id: String,
        #[serde(rename = "fileCount")]
        file_count: usize,
        #[serde(rename = "totalBytes")]
        total_bytes: u64,
    },
    RegisterInbound {
        #[serde(rename = "transferId")]
        transfer_id: String,
        #[serde(rename = "fileCount")]
        file_count: usize,
        #[serde(rename = "totalBytes")]
        total_bytes: u64,
    },
    RespondConsent {
        #[serde(rename = "transferId")]
        transfer_id: String,
        accept: bool,
    },
    CancelTransfer {
        #[serde(rename = "transferId")]
        transfer_id: String,
    },
    ShutdownHost,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum HostMessage {
    Response {
        #[serde(rename = "requestId")]
        request_id: String,
        payload: ResponsePayload,
    },
    Event {
        seq: u64,
        event: HostEvent,
    },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "camelCase")]
pub enum ResponsePayload {
    HelloAck {
        #[serde(rename = "protocolMajor")]
        protocol_major: u16,
        #[serde(rename = "protocolMinor")]
        protocol_minor: u16,
        #[serde(rename = "hostInstanceId")]
        host_instance_id: String,
        capabilities: Vec<CapabilitySummary>,
    },
    Snapshot {
        #[serde(rename = "hostInstanceId")]
        host_instance_id: String,
        visibility: VisibilityDto,
        #[serde(rename = "activeTransfers")]
        active_transfers: Vec<TransferSummary>,
        #[serde(rename = "eventSeq")]
        event_seq: u64,
    },
    Ack {
        ok: bool,
    },
    Error {
        code: IpcErrorCode,
        message: String,
    },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "camelCase")]
pub enum HostEvent {
    VisibilityChanged {
        visibility: VisibilityDto,
    },
    TransferUpdated {
        transfer: TransferSummary,
    },
    SnapshotRequired {
        #[serde(rename = "latestSeq")]
        latest_seq: u64,
    },
    HostShuttingDown,
}

#[derive(Debug)]
pub enum FramingError {
    EmptyFrame,
    FrameTooLarge { len: usize, max: usize },
    Truncated,
    MalformedJson(serde_json::Error),
    Io(io::Error),
}

impl fmt::Display for FramingError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::EmptyFrame => write!(f, "IPC frame length must be nonzero"),
            Self::FrameTooLarge { len, max } => {
                write!(f, "IPC frame length {len} exceeds maximum {max} bytes")
            }
            Self::Truncated => write!(f, "IPC frame truncated before EOF"),
            Self::MalformedJson(err) => write!(f, "Malformed IPC JSON: {err}"),
            Self::Io(err) => write!(f, "IPC I/O error: {err}"),
        }
    }
}

impl std::error::Error for FramingError {}

pub fn encode_frame<T: Serialize>(value: &T) -> Result<Vec<u8>, FramingError> {
    let payload = serde_json::to_vec(value).map_err(FramingError::MalformedJson)?;
    if payload.is_empty() {
        return Err(FramingError::EmptyFrame);
    }
    if payload.len() > MAX_IPC_FRAME_BYTES {
        return Err(FramingError::FrameTooLarge {
            len: payload.len(),
            max: MAX_IPC_FRAME_BYTES,
        });
    }
    let len = u32::try_from(payload.len()).map_err(|_| FramingError::FrameTooLarge {
        len: payload.len(),
        max: MAX_IPC_FRAME_BYTES,
    })?;
    let mut frame = Vec::with_capacity(4 + payload.len());
    frame.extend_from_slice(&len.to_le_bytes());
    frame.extend_from_slice(&payload);
    Ok(frame)
}

pub fn decode_frame<T: DeserializeOwned>(frame: &[u8]) -> Result<T, FramingError> {
    if frame.len() < 4 {
        return Err(FramingError::Truncated);
    }
    let len = u32::from_le_bytes([frame[0], frame[1], frame[2], frame[3]]) as usize;
    if len == 0 {
        return Err(FramingError::EmptyFrame);
    }
    if len > MAX_IPC_FRAME_BYTES {
        return Err(FramingError::FrameTooLarge {
            len,
            max: MAX_IPC_FRAME_BYTES,
        });
    }
    if frame.len() != 4 + len {
        return Err(FramingError::Truncated);
    }
    serde_json::from_slice(&frame[4..]).map_err(FramingError::MalformedJson)
}

pub async fn write_frame<W, T>(writer: &mut W, value: &T) -> Result<(), FramingError>
where
    W: AsyncWrite + Unpin,
    T: Serialize,
{
    let frame = encode_frame(value)?;
    writer.write_all(&frame).await.map_err(FramingError::Io)?;
    writer.flush().await.map_err(FramingError::Io)?;
    Ok(())
}

/// Reads a single length-prefixed JSON frame. Returns `Ok(None)` on clean EOF
/// between frames, and `Err(FramingError::Truncated)` on partial EOF mid-frame.
pub async fn read_frame<R, T>(reader: &mut R) -> Result<Option<T>, FramingError>
where
    R: AsyncRead + Unpin,
    T: DeserializeOwned,
{
    let mut header = [0u8; 4];
    let first = reader
        .read(&mut header[..1])
        .await
        .map_err(FramingError::Io)?;
    if first == 0 {
        return Ok(None);
    }
    reader.read_exact(&mut header[1..]).await.map_err(|err| {
        if err.kind() == io::ErrorKind::UnexpectedEof {
            FramingError::Truncated
        } else {
            FramingError::Io(err)
        }
    })?;
    let len = u32::from_le_bytes(header) as usize;
    if len == 0 {
        return Err(FramingError::EmptyFrame);
    }
    if len > MAX_IPC_FRAME_BYTES {
        return Err(FramingError::FrameTooLarge {
            len,
            max: MAX_IPC_FRAME_BYTES,
        });
    }
    let mut payload = vec![0u8; len];
    reader.read_exact(&mut payload).await.map_err(|err| {
        if err.kind() == io::ErrorKind::UnexpectedEof {
            FramingError::Truncated
        } else {
            FramingError::Io(err)
        }
    })?;
    let decoded = serde_json::from_slice(&payload).map_err(FramingError::MalformedJson)?;
    Ok(Some(decoded))
}
