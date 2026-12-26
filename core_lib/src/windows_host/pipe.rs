//! Windows per-user named-pipe transport, explicit DACL, and caller verification.
//!
//! All `unsafe` Win32 calls are isolated in this module with RAII guards
//! (`OwnedHandle`, `LocalFreeGuard`) and explicit `SAFETY` invariants.
//!
//! Same-user threat model boundary:
//! - Protects against remote callers (`PIPE_REJECT_REMOTE_CLIENTS`), other local
//!   Windows users (protected DACL restricted to current user SID + `EqualSid`),
//!   other desktop sessions (`ProcessIdToSessionId`), and cross-user spoofed pipe
//!   servers (per-user mutex + `FILE_FLAG_FIRST_PIPE_INSTANCE`).
//! - Does NOT isolate two untrusted processes running as the same Windows user
//!   in the same desktop session.

use std::ffi::OsStr;
use std::fs::File;
use std::io::{self, ErrorKind, Read, Write};
use std::mem::size_of;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::ptr::{null, null_mut};
use std::sync::{Arc, Mutex};

use sha2::{Digest, Sha256};
use windows_sys::Win32::Foundation::{
    GetLastError, LocalFree, ERROR_ALREADY_EXISTS, ERROR_INSUFFICIENT_BUFFER, ERROR_PIPE_CONNECTED,
    HANDLE, HLOCAL, INVALID_HANDLE_VALUE,
};
use windows_sys::Win32::Security::Authorization::{
    ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW, SDDL_REVISION_1,
};
use windows_sys::Win32::Security::{
    EqualSid, GetTokenInformation, TokenUser, PSECURITY_DESCRIPTOR, PSID, SECURITY_ATTRIBUTES,
    TOKEN_QUERY, TOKEN_USER,
};
use windows_sys::Win32::Storage::FileSystem::{FILE_FLAG_FIRST_PIPE_INSTANCE, PIPE_ACCESS_DUPLEX};
use windows_sys::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, GetNamedPipeClientProcessId,
    PIPE_READMODE_BYTE, PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_WAIT,
};
use windows_sys::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows_sys::Win32::System::Threading::{
    CreateMutexW, GetCurrentProcess, GetCurrentProcessId, OpenProcess, OpenProcessToken,
    PROCESS_QUERY_LIMITED_INFORMATION,
};

use crate::windows_host::protocol::{
    decode_frame, encode_frame, ClientMessage, MAX_IPC_FRAME_BYTES,
};
use crate::windows_host::session::HostController;

const PIPE_BUFFER_BYTES: u32 = MAX_IPC_FRAME_BYTES as u32;
const PIPE_MAX_INSTANCES: u32 = 4;

#[derive(Clone, Debug)]
pub struct CurrentUserIdentity {
    pub sid_string: String,
    pub sid_bytes: Vec<u8>,
    pub session_id: u32,
}

struct LocalFreeGuard {
    ptr: HLOCAL,
}

impl LocalFreeGuard {
    fn new(ptr: HLOCAL) -> Self {
        Self { ptr }
    }
}

impl Drop for LocalFreeGuard {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            // SAFETY: `self.ptr` was allocated by a Win32 API documented to require `LocalFree`.
            unsafe {
                LocalFree(self.ptr);
            }
        }
    }
}

pub struct SecurityDescriptorGuard {
    sd: PSECURITY_DESCRIPTOR,
}

impl SecurityDescriptorGuard {
    pub fn from_sddl(sddl: &str) -> io::Result<Self> {
        let wide = to_wide_nul(sddl)?;
        let mut sd: PSECURITY_DESCRIPTOR = null_mut();
        // SAFETY: `wide` is NUL-terminated UTF-16 and `sd` is a writable out-pointer.
        let ok = unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                wide.as_ptr(),
                SDDL_REVISION_1,
                &mut sd,
                null_mut(),
            )
        };
        if ok == 0 || sd.is_null() {
            return Err(io::Error::last_os_error());
        }
        Ok(Self { sd })
    }

    fn security_attributes(&self) -> SECURITY_ATTRIBUTES {
        SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
            lpSecurityDescriptor: self.sd,
            bInheritHandle: 0,
        }
    }
}

impl Drop for SecurityDescriptorGuard {
    fn drop(&mut self) {
        if !self.sd.is_null() {
            // SAFETY: `self.sd` was allocated by `ConvertStringSecurityDescriptorToSecurityDescriptorW`.
            unsafe {
                LocalFree(self.sd);
            }
        }
    }
}

pub struct SingleInstanceGuard {
    _handle: OwnedHandle,
}

impl SingleInstanceGuard {
    pub fn acquire(mutex_name: &str, sd: &SecurityDescriptorGuard) -> io::Result<Self> {
        let wide = to_wide_nul(mutex_name)?;
        let sa = sd.security_attributes();
        // SAFETY: `sa` and `wide` outlive `CreateMutexW`; returned handle is wrapped in `OwnedHandle`.
        let raw = unsafe { CreateMutexW(&sa, 1, wide.as_ptr()) };
        if raw.is_null() || raw == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: `raw` is a valid newly returned mutex handle.
        let handle = unsafe { OwnedHandle::from_raw_handle(raw) };
        // SAFETY: `GetLastError` reads thread-local error immediately after `CreateMutexW`.
        let last = unsafe { GetLastError() };
        if last == ERROR_ALREADY_EXISTS {
            return Err(io::Error::new(
                ErrorKind::AlreadyExists,
                "Another per-user rquickshare-win-host instance is already running",
            ));
        }
        Ok(Self { _handle: handle })
    }
}

/// Protected DACL granting full access strictly to the current user SID.
pub fn build_per_user_sddl(user_sid: &str) -> String {
    format!("D:P(A;;GA;;;{user_sid})")
}

pub fn default_pipe_name(user_sid: &str) -> String {
    format!(r"\\.\pipe\rquickshare-host-{}", sid_hash_prefix(user_sid))
}

pub fn default_mutex_name(user_sid: &str) -> String {
    format!(r"Local\rquickshare-win-host-{}", sid_hash_prefix(user_sid))
}

fn sid_hash_prefix(user_sid: &str) -> String {
    let digest = Sha256::digest(user_sid.as_bytes());
    hex::encode(&digest[..8])
}

pub fn current_user_identity() -> io::Result<CurrentUserIdentity> {
    // SAFETY: `GetCurrentProcess` returns a pseudo-handle requiring no close.
    let process = unsafe { GetCurrentProcess() };
    let sid_bytes = query_process_user_sid(process)?;
    let sid_string = sid_bytes_to_string(&sid_bytes)?;
    // SAFETY: `GetCurrentProcessId` has no preconditions.
    let pid = unsafe { GetCurrentProcessId() };
    let session_id = query_process_session_id(pid)?;
    Ok(CurrentUserIdentity {
        sid_string,
        sid_bytes,
        session_id,
    })
}

pub fn create_pipe_instance(
    pipe_name: &str,
    sd: &SecurityDescriptorGuard,
    first_instance: bool,
) -> io::Result<OwnedHandle> {
    let wide = to_wide_nul(pipe_name)?;
    let sa = sd.security_attributes();
    let mut open_mode = PIPE_ACCESS_DUPLEX;
    if first_instance {
        open_mode |= FILE_FLAG_FIRST_PIPE_INSTANCE;
    }
    let pipe_mode = PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS;

    // SAFETY: `wide` and `sa` outlive `CreateNamedPipeW`; any valid handle is wrapped in `OwnedHandle`.
    let raw = unsafe {
        CreateNamedPipeW(
            wide.as_ptr(),
            open_mode,
            pipe_mode,
            PIPE_MAX_INSTANCES,
            PIPE_BUFFER_BYTES,
            PIPE_BUFFER_BYTES,
            0,
            &sa,
        )
    };
    if raw == INVALID_HANDLE_VALUE || raw.is_null() {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: `raw` is a valid newly opened named-pipe server handle.
    Ok(unsafe { OwnedHandle::from_raw_handle(raw) })
}

pub fn verify_pipe_caller(
    pipe: &OwnedHandle,
    expected_user_sid: &[u8],
    expected_session_id: u32,
) -> io::Result<()> {
    let mut client_pid: u32 = 0;
    // SAFETY: `pipe` is a valid connected named-pipe handle and `client_pid` is writable.
    let ok = unsafe { GetNamedPipeClientProcessId(pipe.as_raw_handle(), &mut client_pid) };
    if ok == 0 || client_pid == 0 {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Unable to query named-pipe client process ID",
        ));
    }

    let client_session = query_process_session_id(client_pid)?;
    if client_session != expected_session_id {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Named-pipe client session ID does not match host session",
        ));
    }

    // SAFETY: `OpenProcess` requests minimal query-only access; valid handle wrapped in `OwnedHandle`.
    let raw_proc = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, client_pid) };
    if raw_proc.is_null() || raw_proc == INVALID_HANDLE_VALUE {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Unable to open named-pipe client process for SID verification",
        ));
    }
    // SAFETY: `raw_proc` is a valid newly opened process handle.
    let proc_handle = unsafe { OwnedHandle::from_raw_handle(raw_proc) };
    let client_sid = query_process_user_sid(proc_handle.as_raw_handle())?;

    // SAFETY: Both `client_sid` and `expected_user_sid` hold valid Win32 SID buffers from `GetTokenInformation`.
    let equal = unsafe {
        EqualSid(
            client_sid.as_ptr() as PSID,
            expected_user_sid.as_ptr() as PSID,
        )
    };
    if equal == 0 {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Named-pipe client user SID does not match host user SID",
        ));
    }
    Ok(())
}

/// Runs the per-user Windows named-pipe host loop until `ShutdownHost` is received.
pub fn serve_named_pipe_sync(
    pipe_name_override: Option<&str>,
    mutex_name_override: Option<&str>,
    controller: Arc<Mutex<HostController>>,
) -> io::Result<()> {
    let identity = current_user_identity()?;
    let sddl = build_per_user_sddl(&identity.sid_string);
    let sd = SecurityDescriptorGuard::from_sddl(&sddl)?;
    let mutex_name = mutex_name_override
        .map(str::to_owned)
        .unwrap_or_else(|| default_mutex_name(&identity.sid_string));
    let _single_instance = SingleInstanceGuard::acquire(&mutex_name, &sd)?;

    let pipe_name = pipe_name_override
        .map(str::to_owned)
        .unwrap_or_else(|| default_pipe_name(&identity.sid_string));

    let pipe = create_pipe_instance(&pipe_name, &sd, true)?;
    let mut pipe_file = File::from(pipe);

    loop {
        if controller
            .lock()
            .expect("host controller lock")
            .is_shutdown_requested()
        {
            break;
        }

        // SAFETY: `pipe_file` owns a valid server-side named-pipe handle.
        let connected = unsafe { ConnectNamedPipe(pipe_file.as_raw_handle(), null_mut()) };
        if connected == 0 {
            // SAFETY: `GetLastError` reads thread-local error immediately after `ConnectNamedPipe`.
            let err = unsafe { GetLastError() };
            if err != ERROR_PIPE_CONNECTED {
                return Err(io::Error::from_raw_os_error(err as i32));
            }
        }

        // Borrow handle without transferring ownership to verify caller SID + session ID.
        let verify_result = verify_connected_file(&pipe_file, &identity);
        if verify_result.is_ok() {
            let _ = serve_sync_stream(&controller, &mut pipe_file);
        }

        // SAFETY: Disconnects current client cleanly so the next client can connect.
        unsafe {
            DisconnectNamedPipe(pipe_file.as_raw_handle());
        }
    }

    Ok(())
}

fn verify_connected_file(pipe_file: &File, identity: &CurrentUserIdentity) -> io::Result<()> {
    let mut client_pid: u32 = 0;
    // SAFETY: `pipe_file` holds a valid connected named-pipe handle.
    let ok = unsafe { GetNamedPipeClientProcessId(pipe_file.as_raw_handle(), &mut client_pid) };
    if ok == 0 || client_pid == 0 {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Unable to query named-pipe client process ID",
        ));
    }
    let client_session = query_process_session_id(client_pid)?;
    if client_session != identity.session_id {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Named-pipe client session mismatch",
        ));
    }
    // SAFETY: Minimal query-only process open wrapped immediately in `OwnedHandle`.
    let raw_proc = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, client_pid) };
    if raw_proc.is_null() || raw_proc == INVALID_HANDLE_VALUE {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Unable to open client process",
        ));
    }
    // SAFETY: `raw_proc` is a valid process handle.
    let proc_handle = unsafe { OwnedHandle::from_raw_handle(raw_proc) };
    let client_sid = query_process_user_sid(proc_handle.as_raw_handle())?;
    // SAFETY: Both SID buffers are valid Win32 SIDs.
    let equal = unsafe {
        EqualSid(
            client_sid.as_ptr() as PSID,
            identity.sid_bytes.as_ptr() as PSID,
        )
    };
    if equal == 0 {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Named-pipe client user SID mismatch",
        ));
    }
    Ok(())
}

fn serve_sync_stream<S: Read + Write>(
    controller: &Arc<Mutex<HostController>>,
    stream: &mut S,
) -> io::Result<()> {
    let session_id = controller
        .lock()
        .expect("host controller lock")
        .connect_client();
    let res = (|| -> io::Result<()> {
        loop {
            let Some(msg) = read_frame_sync(stream)? else {
                break;
            };
            let (response, events, shutting_down) = {
                let mut guard = controller.lock().expect("host controller lock");
                let response = guard.handle_message(session_id, msg);
                let events = guard.drain_events(session_id);
                let shutting_down = guard.is_shutdown_requested();
                (response, events, shutting_down)
            };
            let resp_bytes = encode_frame(&response)
                .map_err(|err| io::Error::new(ErrorKind::InvalidData, err.to_string()))?;
            stream.write_all(&resp_bytes)?;
            for ev in events {
                let ev_bytes = encode_frame(&ev)
                    .map_err(|err| io::Error::new(ErrorKind::InvalidData, err.to_string()))?;
                stream.write_all(&ev_bytes)?;
            }
            stream.flush()?;
            if shutting_down {
                break;
            }
        }
        Ok(())
    })();
    if let Ok(mut guard) = controller.lock() {
        guard.disconnect_client(session_id);
    }
    res
}

fn read_frame_sync<R: Read>(reader: &mut R) -> io::Result<Option<ClientMessage>> {
    let mut header = [0u8; 4];
    match reader.read(&mut header[..1])? {
        0 => return Ok(None),
        _ => {}
    }
    reader.read_exact(&mut header[1..])?;
    let len = u32::from_le_bytes(header) as usize;
    if len == 0 || len > MAX_IPC_FRAME_BYTES {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "Invalid IPC frame length",
        ));
    }
    let mut buf = vec![0u8; 4 + len];
    buf[..4].copy_from_slice(&header);
    reader.read_exact(&mut buf[4..])?;
    let msg = decode_frame::<ClientMessage>(&buf)
        .map_err(|err| io::Error::new(ErrorKind::InvalidData, err.to_string()))?;
    Ok(Some(msg))
}

fn query_process_session_id(pid: u32) -> io::Result<u32> {
    let mut session_id: u32 = 0;
    // SAFETY: `session_id` is a writable out-pointer.
    let ok = unsafe { ProcessIdToSessionId(pid, &mut session_id) };
    if ok == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(session_id)
}

fn query_process_user_sid(process: HANDLE) -> io::Result<Vec<u8>> {
    let mut raw_token: HANDLE = null_mut();
    // SAFETY: `process` is a valid process handle and `raw_token` is a writable out-pointer.
    let ok = unsafe { OpenProcessToken(process, TOKEN_QUERY, &mut raw_token) };
    if ok == 0 || raw_token.is_null() {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: `raw_token` is a valid newly opened token handle.
    let token = unsafe { OwnedHandle::from_raw_handle(raw_token) };

    let mut needed: u32 = 0;
    // SAFETY: Querying required buffer length with null buffer is documented Win32 usage.
    unsafe {
        GetTokenInformation(token.as_raw_handle(), TokenUser, null_mut(), 0, &mut needed);
    }
    // SAFETY: `GetLastError` checks expected insufficient-buffer status.
    let err = unsafe { GetLastError() };
    if err != ERROR_INSUFFICIENT_BUFFER || needed == 0 {
        return Err(io::Error::from_raw_os_error(err as i32));
    }

    let mut buf = vec![0u8; needed as usize];
    // SAFETY: `buf` has at least `needed` writable bytes for `TOKEN_USER` + trailing SID.
    let ok = unsafe {
        GetTokenInformation(
            token.as_raw_handle(),
            TokenUser,
            buf.as_mut_ptr().cast(),
            needed,
            &mut needed,
        )
    };
    if ok == 0 {
        return Err(io::Error::last_os_error());
    }

    // SAFETY: `buf` contains a valid `TOKEN_USER` header returned by `GetTokenInformation`.
    let token_user = unsafe { &*buf.as_ptr().cast::<TOKEN_USER>() };
    let sid_ptr = token_user.User.Sid as *const u8;
    if sid_ptr.is_null() {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "TokenUser contained null SID",
        ));
    }
    // Copy raw SID bytes out of `buf`: SID header is 8 bytes + 4 * sub_authority_count.
    let base = buf.as_ptr() as usize;
    let sid_addr = sid_ptr as usize;
    if sid_addr < base || sid_addr + 8 > base + buf.len() {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "TokenUser SID pointer out of bounds",
        ));
    }
    // SAFETY: Bounds verified above; byte 1 of a Win32 SID is SubAuthorityCount.
    let sub_auth_count = unsafe { *sid_ptr.add(1) } as usize;
    let sid_len = 8 + sub_auth_count * 4;
    if sid_addr + sid_len > base + buf.len() {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "TokenUser SID length out of bounds",
        ));
    }
    // SAFETY: `sid_ptr..sid_ptr + sid_len` lies strictly inside `buf`.
    let slice = unsafe { core::slice::from_raw_parts(sid_ptr, sid_len) };
    Ok(slice.to_vec())
}

fn sid_bytes_to_string(sid_bytes: &[u8]) -> io::Result<String> {
    let mut wide_ptr: windows_sys::core::PWSTR = null_mut();
    // SAFETY: `sid_bytes` is a valid Win32 SID; returned `wide_ptr` is freed by `LocalFreeGuard`.
    let ok = unsafe { ConvertSidToStringSidW(sid_bytes.as_ptr() as PSID, &mut wide_ptr) };
    if ok == 0 || wide_ptr.is_null() {
        return Err(io::Error::last_os_error());
    }
    let _guard = LocalFreeGuard::new(wide_ptr.cast());
    let mut len = 0usize;
    // SAFETY: `ConvertSidToStringSidW` returns a NUL-terminated UTF-16 string.
    while unsafe { *wide_ptr.add(len) } != 0 {
        len += 1;
    }
    // SAFETY: `len` UTF-16 units precede the NUL terminator.
    let slice = unsafe { core::slice::from_raw_parts(wide_ptr, len) };
    Ok(String::from_utf16_lossy(slice))
}

fn to_wide_nul(value: &str) -> io::Result<Vec<u16>> {
    let mut wide: Vec<u16> = OsStr::new(value).encode_wide().collect();
    if wide.contains(&0) {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "Win32 string contains interior NUL",
        ));
    }
    wide.push(0);
    Ok(wide)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::windows_host::protocol::{
        ClientCommand, HostMessage, ResponsePayload, PROTOCOL_MAJOR, PROTOCOL_MINOR,
    };

    fn unique_suffix() -> String {
        HostController::new().host_instance_id().to_owned()
    }

    #[test]
    fn given_current_windows_user_when_building_sddl_and_single_instance_mutex_then_second_instance_is_rejected(
    ) {
        // Arrange
        let id = current_user_identity().unwrap();
        let sddl = build_per_user_sddl(&id.sid_string);
        let sd = SecurityDescriptorGuard::from_sddl(&sddl).unwrap();
        let unique_mutex = format!(r"Local\rquickshare-test-mutex-{}", unique_suffix());

        // Act
        let first = SingleInstanceGuard::acquire(&unique_mutex, &sd).unwrap();
        let second = SingleInstanceGuard::acquire(&unique_mutex, &sd);

        // Assert
        assert!(id.sid_string.starts_with("S-1-"));
        assert!(sddl.starts_with("D:P(A;;GA;;;S-1-"));
        assert!(second.is_err());
        assert_eq!(second.err().unwrap().kind(), ErrorKind::AlreadyExists);
        drop(first);
    }

    #[test]
    fn given_first_pipe_instance_when_spoofed_second_first_instance_is_attempted_then_rejected() {
        // Arrange
        let id = current_user_identity().unwrap();
        let sd = SecurityDescriptorGuard::from_sddl(&build_per_user_sddl(&id.sid_string)).unwrap();
        let pipe_name = format!(r"\\.\pipe\rquickshare-spoof-{}", unique_suffix());

        // Act
        let first = create_pipe_instance(&pipe_name, &sd, true).unwrap();
        let spoof = create_pipe_instance(&pipe_name, &sd, true);

        // Assert
        assert!(spoof.is_err());
        drop(first);
    }

    #[test]
    fn given_windows_named_pipe_host_when_client_disconnects_and_reconnects_then_transfer_survives_and_caller_verified(
    ) {
        // Arrange
        let pipe_name = format!(r"\\.\pipe\rquickshare-loop-{}", unique_suffix());
        let mutex_name = format!(r"Local\rquickshare-loop-{}", unique_suffix());
        let controller = Arc::new(Mutex::new(HostController::new()));
        let server_controller = controller.clone();
        let server_pipe = pipe_name.clone();
        let server_mutex = mutex_name.clone();

        let server = std::thread::spawn(move || {
            serve_named_pipe_sync(Some(&server_pipe), Some(&server_mutex), server_controller)
                .unwrap();
        });

        let mut client1 = loop {
            match std::fs::OpenOptions::new()
                .read(true)
                .write(true)
                .open(&pipe_name)
            {
                Ok(f) => break f,
                Err(_) => std::thread::sleep(std::time::Duration::from_millis(20)),
            }
        };

        // Act: Client 1 handshakes, starts a transfer, and disconnects.
        let hello1 = encode_frame(&ClientMessage {
            request_id: "r1".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::Hello {
                protocol_major: PROTOCOL_MAJOR,
                protocol_minor: PROTOCOL_MINOR,
                client_name: "win-ci-test".to_owned(),
            },
        })
        .unwrap();
        client1.write_all(&hello1).unwrap();
        client1.flush().unwrap();
        let resp1 = read_host_frame_sync(&mut client1);
        let host_id = match resp1 {
            HostMessage::Response {
                payload:
                    ResponsePayload::HelloAck {
                        host_instance_id, ..
                    },
                ..
            } => host_instance_id,
            other => panic!("unexpected response: {other:?}"),
        };

        let start = encode_frame(&ClientMessage {
            request_id: "r2".to_owned(),
            expected_host_instance_id: Some(host_id.clone()),
            command: ClientCommand::StartSend {
                transfer_id: "tx-win-1".to_owned(),
                file_count: 1,
                total_bytes: 512,
            },
        })
        .unwrap();
        client1.write_all(&start).unwrap();
        client1.flush().unwrap();
        let _ack = read_host_frame_sync(&mut client1);
        let _ev = read_host_frame_sync(&mut client1);
        drop(client1);

        // Client 2 reconnects, fetches Snapshot, verifies transfer survived, then shuts down host.
        let mut client2 = loop {
            match std::fs::OpenOptions::new()
                .read(true)
                .write(true)
                .open(&pipe_name)
            {
                Ok(f) => break f,
                Err(_) => std::thread::sleep(std::time::Duration::from_millis(20)),
            }
        };
        let hello2 = encode_frame(&ClientMessage {
            request_id: "r3".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::Hello {
                protocol_major: PROTOCOL_MAJOR,
                protocol_minor: PROTOCOL_MINOR,
                client_name: "win-ci-test-2".to_owned(),
            },
        })
        .unwrap();
        client2.write_all(&hello2).unwrap();
        client2.flush().unwrap();
        let _ = read_host_frame_sync(&mut client2);

        let snap_req = encode_frame(&ClientMessage {
            request_id: "r4".to_owned(),
            expected_host_instance_id: Some(host_id),
            command: ClientCommand::GetSnapshot,
        })
        .unwrap();
        client2.write_all(&snap_req).unwrap();
        client2.flush().unwrap();
        let snap_resp = read_host_frame_sync(&mut client2);

        let shutdown_req = encode_frame(&ClientMessage {
            request_id: "r5".to_owned(),
            expected_host_instance_id: None,
            command: ClientCommand::ShutdownHost,
        })
        .unwrap();
        client2.write_all(&shutdown_req).unwrap();
        client2.flush().unwrap();
        let _ = read_host_frame_sync(&mut client2);
        drop(client2);

        server.join().unwrap();

        // Assert
        match snap_resp {
            HostMessage::Response {
                payload:
                    ResponsePayload::Snapshot {
                        active_transfers, ..
                    },
                ..
            } => {
                assert_eq!(active_transfers.len(), 1);
                assert_eq!(active_transfers[0].transfer_id, "tx-win-1");
            }
            other => panic!("expected Snapshot, got {other:?}"),
        }
    }

    fn read_host_frame_sync(stream: &mut File) -> HostMessage {
        let mut header = [0u8; 4];
        stream.read_exact(&mut header).unwrap();
        let len = u32::from_le_bytes(header) as usize;
        let mut buf = vec![0u8; 4 + len];
        buf[..4].copy_from_slice(&header);
        stream.read_exact(&mut buf[4..]).unwrap();
        decode_frame::<HostMessage>(&buf).unwrap()
    }
}
