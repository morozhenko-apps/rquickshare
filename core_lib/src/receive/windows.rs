//! Windows handle-anchored safe receive storage for local NTFS.
//!
//! All `unsafe` Win32/NT calls are isolated inside this module, wrapped with
//! RAII `OwnedHandle` ownership, and documented with explicit `SAFETY` invariants.
//!
//! Security model:
//! - Pinning a receive root opens the directory with `FILE_FLAG_OPEN_REPARSE_POINT`,
//!   rejects `FILE_ATTRIBUTE_REPARSE_POINT`, and verifies a local NTFS volume
//!   (rejecting non-NTFS filesystems and SMB/UNC network shares).
//! - Subdirectory traversal and member opening resolve one validated component at a
//!   time via `NtCreateFile` relative to the held `RootDirectory` handle with
//!   `FILE_OPEN_REPARSE_POINT`, rejecting `FILE_ATTRIBUTE_REPARSE_POINT` at every
//!   step to eliminate TOCTOU and intermediate symlink/junction traversal.
//! - Create-time FILE_DELETE_ON_CLOSE protects the staging link from creation.
//!   Publication creates a second link to the same file with no overwrite, relative
//!   to the pinned parent. Closing the handle removes only its original staging link.

use std::ffi::OsStr;
use std::fs::File;
use std::io::{self, ErrorKind};
use std::mem::{offset_of, size_of};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::path::{Path, PathBuf};
use std::ptr::{null, null_mut};
use std::sync::Arc;

use rand::RngCore;
use windows_sys::Wdk::Foundation::OBJECT_ATTRIBUTES;
use windows_sys::Wdk::Storage::FileSystem::{
    FileLinkInformation, NtCreateFile, NtSetInformationFile, FILE_CREATE, FILE_DELETE_ON_CLOSE,
    FILE_DIRECTORY_FILE, FILE_LINK_INFORMATION, FILE_LINK_INFORMATION_0, FILE_NON_DIRECTORY_FILE,
    FILE_OPEN, FILE_OPEN_REPARSE_POINT, FILE_SYNCHRONOUS_IO_NONALERT,
};
use windows_sys::Win32::Foundation::{
    RtlNtStatusToDosError, HANDLE, INVALID_HANDLE_VALUE, NTSTATUS, OBJ_CASE_INSENSITIVE,
    UNICODE_STRING,
};
use windows_sys::Win32::Storage::FileSystem::{
    CreateFileW, FileBasicInfo, GetDriveTypeW, GetFileInformationByHandle, GetFileType,
    GetFinalPathNameByHandleW, GetVolumeInformationByHandleW, SetFileInformationByHandle,
    BY_HANDLE_FILE_INFORMATION, DELETE, FILE_ADD_FILE, FILE_ADD_SUBDIRECTORY,
    FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_NORMAL,
    FILE_ATTRIBUTE_REPARSE_POINT, FILE_ATTRIBUTE_TEMPORARY, FILE_BASIC_INFO,
    FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_LIST_DIRECTORY,
    FILE_READ_ATTRIBUTES, FILE_READ_DATA, FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE,
    FILE_TRAVERSE, FILE_TYPE_DISK, FILE_WRITE_ATTRIBUTES, FILE_WRITE_DATA, OPEN_EXISTING,
    SYNCHRONIZE, VOLUME_NAME_DOS,
};
use windows_sys::Win32::System::IO::IO_STATUS_BLOCK;

use crate::platform::windows_name::{validate_windows_component, validate_windows_relative_path};

const DRIVE_REMOTE: u32 = 4;
const STATUS_OBJECT_NAME_NOT_FOUND: NTSTATUS = 0xC0000034_u32 as NTSTATUS;
const STATUS_OBJECT_NAME_COLLISION: NTSTATUS = 0xC0000035_u32 as NTSTATUS;
const STATUS_ACCESS_DENIED: NTSTATUS = 0xC0000022_u32 as NTSTATUS;
const STATUS_DISK_FULL: NTSTATUS = 0xC000007F_u32 as NTSTATUS;

#[derive(Clone)]
pub(crate) struct WindowsRoot {
    display: PathBuf,
    authority: Arc<OwnedHandle>,
}

pub(crate) struct WindowsPublication {
    parent: OwnedHandle,
    leaf_utf16: Vec<u16>,
    identity: (u32, u32, u32),
}

impl WindowsRoot {
    pub(crate) fn pin(path: &Path) -> io::Result<Self> {
        let wide = encode_wide_null(path.as_os_str())?;
        let access = FILE_LIST_DIRECTORY
            | FILE_ADD_FILE
            | FILE_ADD_SUBDIRECTORY
            | FILE_TRAVERSE
            | FILE_READ_ATTRIBUTES
            | SYNCHRONIZE;
        let share = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
        let flags = FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT;

        // SAFETY: `wide` is a NUL-terminated UTF-16 buffer that outlives the call;
        // `CreateFileW` returns either `INVALID_HANDLE_VALUE` or an owned kernel handle
        // which we immediately wrap in `OwnedHandle`.
        let raw = unsafe {
            CreateFileW(
                wide.as_ptr(),
                access,
                share,
                null(),
                OPEN_EXISTING,
                flags,
                null_mut(),
            )
        };
        if raw == INVALID_HANDLE_VALUE || raw.is_null() {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: `raw` is a valid, non-null handle newly created by `CreateFileW`.
        let handle = unsafe { OwnedHandle::from_raw_handle(raw) };

        verify_non_reparse_directory(&handle)?;
        verify_local_ntfs(&handle)?;

        let display = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
        Ok(Self {
            display,
            authority: Arc::new(handle),
        })
    }

    pub(crate) fn display(&self) -> &Path {
        &self.display
    }

    pub(crate) fn open_received(&self, relative: &str) -> io::Result<File> {
        verify_non_reparse_directory(&self.authority)?;
        if relative == "." {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Receive member path must name a file",
            ));
        }
        let components = validate_windows_relative_path(relative)
            .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;
        let (leaf, parents) = components
            .split_last()
            .ok_or_else(|| io::Error::new(ErrorKind::InvalidInput, "Empty relative path"))?;

        let parent = walk_directory_components(&self.authority, parents, false)?;
        let parent_raw = parent
            .as_ref()
            .map_or(self.authority.as_raw_handle(), |h| h.as_raw_handle());

        let file_handle = nt_create_relative(
            parent_raw,
            leaf,
            FILE_READ_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
            FILE_ATTRIBUTE_NORMAL,
            FILE_SHARE_READ | FILE_SHARE_DELETE,
            FILE_OPEN,
            FILE_NON_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT,
        )?;
        let info = get_file_info(&file_handle)?;
        if info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(io::Error::new(
                ErrorKind::PermissionDenied,
                "Reparse point is not allowed for received files",
            ));
        }
        if info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY != 0 {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Expected regular file, found directory",
            ));
        }
        Ok(File::from(file_handle))
    }

    pub(crate) fn stage_file(&self, destination: &Path) -> io::Result<(File, WindowsPublication)> {
        verify_non_reparse_directory(&self.authority)?;

        let relative_path = destination.strip_prefix(&self.display).map_err(|_| {
            io::Error::new(ErrorKind::InvalidInput, "Destination outside pinned root")
        })?;
        let relative_str = relative_path_to_slash_str(relative_path)?;
        let components = validate_windows_relative_path(&relative_str)
            .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;
        let (leaf, parents) = components
            .split_last()
            .ok_or_else(|| io::Error::new(ErrorKind::InvalidInput, "Empty destination"))?;

        let parent = match walk_directory_components(&self.authority, parents, true)? {
            Some(dir) => dir,
            None => self.authority.try_clone()?,
        };
        verify_non_reparse_directory(&parent)?;

        let staging_name = generate_staging_name();
        if staging_name.eq_ignore_ascii_case(leaf) {
            return Err(io::Error::new(
                ErrorKind::AlreadyExists,
                "Staging and target names coincide",
            ));
        }
        validate_windows_component(&staging_name)
            .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;

        // Create-time deletion remains armed for the original link throughout publication.
        let staged_handle = nt_create_relative(
            parent.as_raw_handle(),
            &staging_name,
            DELETE | FILE_WRITE_DATA | FILE_WRITE_ATTRIBUTES | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
            FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_TEMPORARY,
            0,
            FILE_CREATE,
            FILE_NON_DIRECTORY_FILE
                | FILE_OPEN_REPARSE_POINT
                | FILE_SYNCHRONOUS_IO_NONALERT
                | FILE_DELETE_ON_CLOSE,
        )?;
        let info = get_file_info(&staged_handle)?;
        if info.nNumberOfLinks != 1 {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "Staging file is not singly linked",
            ));
        }
        let identity = file_identity(&info);

        let leaf_utf16: Vec<u16> = OsStr::new(leaf).encode_wide().collect();
        Ok((
            File::from(staged_handle),
            WindowsPublication {
                parent,
                leaf_utf16,
                identity,
            },
        ))
    }
}

impl WindowsPublication {
    pub(crate) fn publish(&self, file: &File, size: u64) -> io::Result<()> {
        let metadata = file.metadata()?;
        if !metadata.is_file() || metadata.len() != size {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "Staged file size mismatch before publication",
            ));
        }
        let info = get_file_info_raw(file.as_raw_handle())?;
        if file_identity(&info) != self.identity
            || info.nNumberOfLinks != 1
            || info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)
                != 0
        {
            return Err(io::Error::new(
                ErrorKind::InvalidData,
                "Staging authority mismatch",
            ));
        }
        ordinary_file_attributes(file.as_raw_handle())?;
        file.sync_all()?;
        verify_non_reparse_directory(&self.parent)?;
        link_relative_no_overwrite(
            file.as_raw_handle(),
            self.parent.as_raw_handle(),
            &self.leaf_utf16,
        )?;
        Ok(())
    }

    pub(crate) fn sync(&self) -> io::Result<()> {
        Ok(())
    }
}

fn relative_path_to_slash_str(path: &Path) -> io::Result<String> {
    let mut parts = Vec::new();
    for component in path.components() {
        match component {
            std::path::Component::Normal(name) => {
                let s = name.to_str().ok_or_else(|| {
                    io::Error::new(ErrorKind::InvalidInput, "Non-UTF-8 path component")
                })?;
                parts.push(s);
            }
            _ => {
                return Err(io::Error::new(
                    ErrorKind::InvalidInput,
                    "Unsafe path component",
                ));
            }
        }
    }
    Ok(parts.join("/"))
}

fn generate_staging_name() -> String {
    let mut bytes = [0u8; 16];
    rand::rng().fill_bytes(&mut bytes);
    format!(".rqs-stage-{}.tmp", hex::encode(bytes))
}

fn encode_wide_null(value: &OsStr) -> io::Result<Vec<u16>> {
    let mut wide: Vec<u16> = value.encode_wide().collect();
    if wide.contains(&0) {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "Path contains interior NUL",
        ));
    }
    wide.push(0);
    Ok(wide)
}

fn get_file_info(handle: &OwnedHandle) -> io::Result<BY_HANDLE_FILE_INFORMATION> {
    get_file_info_raw(handle.as_raw_handle())
}

fn file_identity(info: &BY_HANDLE_FILE_INFORMATION) -> (u32, u32, u32) {
    (
        info.dwVolumeSerialNumber,
        info.nFileIndexHigh,
        info.nFileIndexLow,
    )
}

fn get_file_info_raw(handle: HANDLE) -> io::Result<BY_HANDLE_FILE_INFORMATION> {
    let mut info: BY_HANDLE_FILE_INFORMATION = unsafe { core::mem::zeroed() };
    // SAFETY: `handle` is a valid owned handle and `info` is a valid writable
    // `BY_HANDLE_FILE_INFORMATION` struct.
    let ok = unsafe { GetFileInformationByHandle(handle, &mut info) };
    if ok == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(info)
}

fn verify_non_reparse_directory(handle: &OwnedHandle) -> io::Result<()> {
    let info = get_file_info(handle)?;
    if info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(io::Error::new(
            ErrorKind::PermissionDenied,
            "Reparse point directory is not allowed",
        ));
    }
    if info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY == 0 {
        return Err(io::Error::new(
            ErrorKind::NotADirectory,
            "Handle is not a directory",
        ));
    }
    Ok(())
}

fn verify_local_ntfs(handle: &OwnedHandle) -> io::Result<()> {
    // SAFETY: `handle` is a valid owned handle.
    let file_type = unsafe { GetFileType(handle.as_raw_handle()) };
    if file_type != FILE_TYPE_DISK {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Receive root must reside on a local disk volume",
        ));
    }

    let mut fs_name = [0u16; 64];
    // SAFETY: `handle` is valid; `fs_name` is a writable buffer of length 64 UTF-16 units;
    // null pointers are permitted for optional output parameters.
    let ok = unsafe {
        GetVolumeInformationByHandleW(
            handle.as_raw_handle(),
            null_mut(),
            0,
            null_mut(),
            null_mut(),
            null_mut(),
            fs_name.as_mut_ptr(),
            fs_name.len() as u32,
        )
    };
    if ok == 0 {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Unable to query volume filesystem for receive root",
        ));
    }
    let len = fs_name
        .iter()
        .position(|&c| c == 0)
        .unwrap_or(fs_name.len());
    let fs_str = String::from_utf16_lossy(&fs_name[..len]);
    if !fs_str.eq_ignore_ascii_case("NTFS") {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Safe receive storage currently requires local NTFS",
        ));
    }

    // Reject SMB/UNC network shares via final path prefix and drive type.
    let mut final_path = [0u16; 512];
    // SAFETY: `handle` is valid and `final_path` is a writable UTF-16 buffer of length 512.
    let path_len = unsafe {
        GetFinalPathNameByHandleW(
            handle.as_raw_handle(),
            final_path.as_mut_ptr(),
            final_path.len() as u32,
            VOLUME_NAME_DOS,
        )
    };
    if path_len == 0 {
        return Err(io::Error::last_os_error());
    }
    let used = (path_len as usize).min(final_path.len());
    let final_str = String::from_utf16_lossy(&final_path[..used]);
    let Some(drive_letter) = crate::platform::windows_name::local_dos_drive_letter(&final_str)
    else {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Network shares and non-DOS paths are not supported for safe receive storage",
        ));
    };
    let root_wide = [drive_letter as u16, b':' as u16, b'\\' as u16, 0u16];
    // SAFETY: `root_wide` is a NUL-terminated UTF-16 drive root string.
    let drive_type = unsafe { GetDriveTypeW(root_wide.as_ptr()) };
    if drive_type == DRIVE_REMOTE {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Remote drives are not supported for safe receive storage",
        ));
    }

    Ok(())
}

fn walk_directory_components(
    root: &OwnedHandle,
    parents: &[&str],
    create_missing: bool,
) -> io::Result<Option<OwnedHandle>> {
    let mut current: Option<OwnedHandle> = None;
    for component in parents {
        let parent_raw = current
            .as_ref()
            .map_or(root.as_raw_handle(), |h| h.as_raw_handle());
        let next = open_or_create_subdir(parent_raw, component, create_missing)?;
        verify_non_reparse_directory(&next)?;
        current = Some(next);
    }
    Ok(current)
}

fn open_or_create_subdir(
    parent: HANDLE,
    component: &str,
    create_missing: bool,
) -> io::Result<OwnedHandle> {
    let access = FILE_LIST_DIRECTORY
        | FILE_ADD_FILE
        | FILE_ADD_SUBDIRECTORY
        | FILE_TRAVERSE
        | FILE_READ_ATTRIBUTES
        | SYNCHRONIZE;
    let share = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
    let options = FILE_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT;

    match nt_create_relative(
        parent,
        component,
        access,
        FILE_ATTRIBUTE_NORMAL,
        share,
        FILE_OPEN,
        options,
    ) {
        Ok(handle) => Ok(handle),
        Err(err) if create_missing && err.kind() == ErrorKind::NotFound => {
            match nt_create_relative(
                parent,
                component,
                access,
                FILE_ATTRIBUTE_NORMAL,
                share,
                FILE_CREATE,
                options,
            ) {
                Ok(handle) => Ok(handle),
                Err(create_err) if create_err.kind() == ErrorKind::AlreadyExists => {
                    nt_create_relative(
                        parent,
                        component,
                        access,
                        FILE_ATTRIBUTE_NORMAL,
                        share,
                        FILE_OPEN,
                        options,
                    )
                }
                Err(create_err) => Err(create_err),
            }
        }
        Err(err) => Err(err),
    }
}

fn nt_create_relative(
    root_directory: HANDLE,
    single_component: &str,
    desired_access: u32,
    file_attributes: u32,
    share_access: u32,
    create_disposition: u32,
    create_options: u32,
) -> io::Result<OwnedHandle> {
    validate_windows_component(single_component)
        .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;

    let mut utf16: Vec<u16> = OsStr::new(single_component).encode_wide().collect();
    let byte_len = u16::try_from(utf16.len().saturating_mul(2))
        .map_err(|_| io::Error::new(ErrorKind::InvalidInput, "Component too long"))?;
    let object_name = UNICODE_STRING {
        Length: byte_len,
        MaximumLength: byte_len,
        Buffer: utf16.as_mut_ptr(),
    };
    let object_attributes = OBJECT_ATTRIBUTES {
        Length: size_of::<OBJECT_ATTRIBUTES>() as u32,
        RootDirectory: root_directory,
        ObjectName: &object_name,
        Attributes: OBJ_CASE_INSENSITIVE,
        SecurityDescriptor: null(),
        SecurityQualityOfService: null(),
    };
    let mut io_status = IO_STATUS_BLOCK::default();
    let mut handle: HANDLE = null_mut();

    // SAFETY: `object_attributes` references `object_name` which references `utf16`,
    // all living for the full duration of `NtCreateFile`; `root_directory` is an open
    // directory handle owned by the caller; `handle` and `io_status` are valid out-params.
    let status = unsafe {
        NtCreateFile(
            &mut handle,
            desired_access,
            &object_attributes,
            &mut io_status,
            null(),
            file_attributes,
            share_access,
            create_disposition,
            create_options,
            null(),
            0,
        )
    };
    if status < 0 {
        return Err(ntstatus_to_io_error(status));
    }
    if handle.is_null() || handle == INVALID_HANDLE_VALUE {
        return Err(io::Error::new(
            ErrorKind::Other,
            "NtCreateFile returned an invalid handle",
        ));
    }
    // SAFETY: `NtCreateFile` succeeded and returned a valid newly owned kernel handle.
    Ok(unsafe { OwnedHandle::from_raw_handle(handle) })
}

fn ordinary_file_attributes(handle: HANDLE) -> io::Result<()> {
    let info = FILE_BASIC_INFO {
        FileAttributes: FILE_ATTRIBUTE_NORMAL,
        ..Default::default()
    };
    // SAFETY: the held file handle has FILE_WRITE_ATTRIBUTES and info is an aligned struct.
    let ok = unsafe {
        SetFileInformationByHandle(
            handle,
            FileBasicInfo,
            (&info as *const FILE_BASIC_INFO).cast(),
            size_of::<FILE_BASIC_INFO>() as u32,
        )
    };
    if ok == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn link_relative_no_overwrite(
    file_handle: HANDLE,
    parent_handle: HANDLE,
    leaf_utf16: &[u16],
) -> io::Result<()> {
    let name_bytes = leaf_utf16
        .len()
        .checked_mul(2)
        .and_then(|v| u32::try_from(v).ok())
        .ok_or_else(|| io::Error::new(ErrorKind::InvalidInput, "Filename length overflow"))?;

    // Use the native link call to keep the target leaf relative to the held parent.
    // The variable-length UTF-16 name is contained in the aligned buffer.
    let header_bytes = offset_of!(FILE_LINK_INFORMATION, FileName);
    let total_bytes = header_bytes
        .checked_add(name_bytes as usize)
        .ok_or_else(|| io::Error::new(ErrorKind::InvalidInput, "Link buffer overflow"))?
        .max(size_of::<FILE_LINK_INFORMATION>());
    let words = total_bytes.div_ceil(size_of::<u64>());
    let mut buffer = vec![0u64; words];

    // SAFETY: `buffer` is u64-aligned (satisfying `FILE_LINK_INFORMATION` alignment) and
    // sized to hold the header plus all `leaf_utf16` UTF-16 code units; `file_handle` is the
    // open staging handle with `DELETE` access and `parent_handle` is the pinned parent
    // directory handle, both owned by the caller for the duration of the call.
    let status = unsafe {
        let info = buffer.as_mut_ptr().cast::<FILE_LINK_INFORMATION>();
        (*info).Anonymous = FILE_LINK_INFORMATION_0 { Flags: 0 };
        (*info).RootDirectory = parent_handle;
        (*info).FileNameLength = name_bytes;
        let dst = core::ptr::addr_of_mut!((*info).FileName).cast::<u16>();
        core::ptr::copy_nonoverlapping(leaf_utf16.as_ptr(), dst, leaf_utf16.len());

        let mut io_status = IO_STATUS_BLOCK::default();
        NtSetInformationFile(
            file_handle,
            &mut io_status,
            buffer.as_ptr().cast(),
            total_bytes as u32,
            FileLinkInformation,
        )
    };
    if status < 0 {
        // Preserve Win32 error codes (for example ERROR_ALREADY_EXISTS on collision).
        let code = unsafe { RtlNtStatusToDosError(status) };
        return Err(io::Error::from_raw_os_error(code as i32));
    }
    Ok(())
}

fn ntstatus_to_io_error(status: NTSTATUS) -> io::Error {
    let kind = match status {
        STATUS_OBJECT_NAME_NOT_FOUND => ErrorKind::NotFound,
        STATUS_OBJECT_NAME_COLLISION => ErrorKind::AlreadyExists,
        STATUS_ACCESS_DENIED => ErrorKind::PermissionDenied,
        STATUS_DISK_FULL => ErrorKind::StorageFull,
        _ => ErrorKind::Other,
    };
    io::Error::new(kind, format!("NTSTATUS 0x{:08X}", status as u32))
}

#[cfg(test)]
mod tests {
    use std::io::{Read, Write};
    use std::sync::{Arc, Barrier};

    use super::*;

    #[test]
    fn unrelated_staged_file_cannot_authorize_publication() {
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();
        let (mut original, publication) = root.stage_file(&root.display().join("first")).unwrap();
        let (mut other, _) = root.stage_file(&root.display().join("second")).unwrap();
        original.write_all(b"first").unwrap();
        other.write_all(b"other").unwrap();
        assert_eq!(
            publication.publish(&other, 5).unwrap_err().kind(),
            ErrorKind::InvalidData
        );
        drop(original);
        drop(other);
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 0);
    }

    #[test]
    fn case_folded_target_collision_preserves_existing_file() {
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();
        std::fs::write(dir.path().join("Existing.txt"), b"original").unwrap();
        let (mut file, publication) = root
            .stage_file(&root.display().join("existing.txt"))
            .unwrap();
        file.write_all(b"replacement").unwrap();
        assert!(publication.publish(&file, 11).is_err());
        drop(file);
        assert_eq!(
            std::fs::read(dir.path().join("Existing.txt")).unwrap(),
            b"original"
        );
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 1);
    }

    #[test]
    fn process_exit_preserves_only_completed_publication() {
        const ROOT: &str = "RQS_NTFS_EXIT_TEST_ROOT";
        const MODE: &str = "RQS_NTFS_EXIT_TEST_MODE";
        if let (Some(root), Some(mode)) = (std::env::var_os(ROOT), std::env::var_os(MODE)) {
            let root = WindowsRoot::pin(Path::new(&root)).unwrap();
            let (mut file, publication) = root
                .stage_file(&root.display().join("received.txt"))
                .unwrap();
            file.write_all(b"synthetic data").unwrap();
            if mode == "published" {
                publication.publish(&file, 14).unwrap();
                let info = get_file_info_raw(file.as_raw_handle()).unwrap();
                assert_eq!(file_identity(&info), publication.identity);
                assert_eq!(info.nNumberOfLinks, 2);
            } else {
                assert_eq!(mode, "staged");
            }
            // Bypass Rust destructors: the OS itself must close the original staging link.
            std::process::exit(42);
        }
        for mode in ["staged", "published"] {
            let dir = tempfile::tempdir().unwrap();
            let status = std::process::Command::new(std::env::current_exe().unwrap())
                .args([
                    "--exact",
                    "receive::windows::tests::process_exit_preserves_only_completed_publication",
                ])
                .env(ROOT, dir.path())
                .env(MODE, mode)
                .status()
                .unwrap();
            assert_eq!(status.code(), Some(42));
            let published = dir.path().join("received.txt");
            let entries = std::fs::read_dir(dir.path()).unwrap().count();
            if mode == "published" {
                assert_eq!(entries, 1);
                assert_eq!(std::fs::read(&published).unwrap(), b"synthetic data");
                let root = WindowsRoot::pin(dir.path()).unwrap();
                let file = root.open_received("received.txt").unwrap();
                let info = get_file_info_raw(file.as_raw_handle()).unwrap();
                assert_eq!(info.nNumberOfLinks, 1);
                assert_eq!(
                    info.dwFileAttributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_TEMPORARY),
                    0
                );
            } else {
                assert_eq!(entries, 0);
                assert!(!published.exists());
            }
        }
    }

    #[test]
    fn given_windows_ntfs_root_when_staged_and_published_then_file_persists_without_staging_leftovers(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();
        let target = root.display().join("sub/hello.txt");
        let payload = b"windows-safe-storage-payload";

        // Act
        let (mut file, publication) = root.stage_file(&target).unwrap();
        file.write_all(payload).unwrap();
        publication.publish(&file, payload.len() as u64).unwrap();
        drop(file);

        // Assert
        let mut opened = root.open_received("sub/hello.txt").unwrap();
        let mut read_back = Vec::new();
        opened.read_to_end(&mut read_back).unwrap();
        assert_eq!(read_back, payload);
        let entries: Vec<_> = std::fs::read_dir(dir.path().join("sub"))
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        assert_eq!(entries.len(), 1);
    }

    #[test]
    fn given_cancelled_or_dropped_windows_stage_when_unpublished_then_partial_file_is_deleted() {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();
        let target = root.display().join("cancelled.bin");

        // Act
        {
            let (mut file, _publication) = root.stage_file(&target).unwrap();
            file.write_all(b"partial-bytes").unwrap();
            // Dropped without calling publish (simulates cancellation / abort).
        }

        // Assert
        assert!(!target.exists());
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 0);
    }

    #[test]
    fn given_size_mismatch_on_publish_when_rejected_then_target_is_not_created_and_stage_is_cleaned(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();
        let target = root.display().join("truncated.bin");

        // Act
        let (mut file, publication) = root.stage_file(&target).unwrap();
        file.write_all(b"short").unwrap();
        let result = publication.publish(&file, 1024);
        drop(file);

        // Assert
        assert!(result.is_err());
        assert!(!target.exists());
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 0);
    }

    #[test]
    fn given_concurrent_publications_to_same_name_when_racing_then_exactly_one_wins_without_overwrite(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let root = Arc::new(WindowsRoot::pin(dir.path()).unwrap());
        let barrier = Arc::new(Barrier::new(2));

        // Act
        let handles: Vec<_> = [b"winner-A".as_slice(), b"winner-B".as_slice()]
            .into_iter()
            .map(|body| {
                let root = Arc::clone(&root);
                let barrier = Arc::clone(&barrier);
                std::thread::spawn(move || {
                    let target = root.display().join("race.txt");
                    let (mut file, publication) = root.stage_file(&target).unwrap();
                    file.write_all(body).unwrap();
                    barrier.wait();
                    publication.publish(&file, body.len() as u64).is_ok()
                })
            })
            .collect();
        let successes: usize = handles
            .into_iter()
            .map(|h| usize::from(h.join().unwrap()))
            .sum();

        // Assert
        assert_eq!(successes, 1);
        let content = std::fs::read(dir.path().join("race.txt")).unwrap();
        assert!(content == b"winner-A" || content == b"winner-B");
    }

    #[test]
    fn given_case_insensitive_collision_when_publishing_second_file_then_ntfs_rejects_without_overwrite(
    ) {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();
        let first = root.display().join("Report.txt");
        let second = root.display().join("report.txt");

        // Act
        let (mut f1, p1) = root.stage_file(&first).unwrap();
        f1.write_all(b"first").unwrap();
        p1.publish(&f1, 5).unwrap();
        drop(f1);

        let (mut f2, p2) = root.stage_file(&second).unwrap();
        f2.write_all(b"second").unwrap();
        let conflict = p2.publish(&f2, 6);
        drop(f2);

        // Assert
        assert!(conflict.is_err());
        assert_eq!(
            std::fs::read(dir.path().join("Report.txt")).unwrap(),
            b"first"
        );
    }

    #[test]
    fn given_traversal_ads_or_reserved_name_when_staging_or_opening_then_rejected() {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();

        // Act / Assert
        for bad in ["../escape.txt", "file.txt:ads", "CON.txt", "sub/NUL", "a."] {
            assert!(root.open_received(bad).is_err());
            assert!(root.stage_file(&root.display().join(bad)).is_err());
        }
    }

    #[test]
    fn given_pinned_root_when_directory_is_renamed_away_then_authority_remains_bound_to_original_object(
    ) {
        // Arrange
        let parent = tempfile::tempdir().unwrap();
        let original = parent.path().join("inbox");
        let moved = parent.path().join("inbox-moved");
        std::fs::create_dir(&original).unwrap();
        let root = WindowsRoot::pin(&original).unwrap();

        // Simulate TOCTOU directory swap after pinning.
        std::fs::rename(&original, &moved).unwrap();
        std::fs::create_dir(&original).unwrap();

        // Act
        let (mut file, publication) = root.stage_file(&root.display().join("bound.txt")).unwrap();
        file.write_all(b"pinned").unwrap();
        publication.publish(&file, 6).unwrap();
        drop(file);

        // Assert: file landed in the original pinned object (now at `moved`), NOT the swapped path.
        assert!(!original.join("bound.txt").exists());
        assert_eq!(std::fs::read(moved.join("bound.txt")).unwrap(), b"pinned");
    }

    fn create_ntfs_junction(junction: &Path, target: &Path) {
        let status = std::process::Command::new("cmd")
            .args(["/C", "mklink", "/J"])
            .arg(junction)
            .arg(target)
            .status()
            .expect("invoke cmd mklink /J");
        assert!(status.success(), "mklink /J failed with status {status}");
    }

    #[test]
    fn given_ntfs_junction_root_when_pinning_then_reparse_point_is_rejected() {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let target = base.path().join("real_target");
        let junction = base.path().join("junction_root");
        std::fs::create_dir(&target).unwrap();
        create_ntfs_junction(&junction, &target);

        // Act
        let result = WindowsRoot::pin(&junction);

        // Assert
        assert!(result.is_err());
        assert_eq!(result.err().unwrap().kind(), ErrorKind::PermissionDenied);
    }

    #[test]
    fn given_intermediate_ntfs_junction_when_staging_or_opening_then_reparse_traversal_is_rejected()
    {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let root_dir = base.path().join("inbox");
        let outside = base.path().join("outside");
        std::fs::create_dir(&root_dir).unwrap();
        std::fs::create_dir(&outside).unwrap();
        std::fs::write(outside.join("outside.txt"), b"outside").unwrap();
        let junction = root_dir.join("jump");
        create_ntfs_junction(&junction, &outside);

        let root = WindowsRoot::pin(&root_dir).unwrap();

        // Act
        let stage_res = root.stage_file(&root.display().join("jump/escape.txt"));
        let open_res = root.open_received("jump/outside.txt");

        // Assert
        assert!(stage_res.is_err());
        assert!(open_res.is_err());
        assert!(!outside.join("escape.txt").exists());
    }

    #[test]
    fn given_non_directory_or_missing_root_when_pinning_then_fails_closed() {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let regular_file = base.path().join("not_a_dir.txt");
        std::fs::write(&regular_file, b"data").unwrap();
        let missing = base.path().join("does_not_exist");

        // Act / Assert
        assert!(WindowsRoot::pin(&regular_file).is_err());
        assert!(WindowsRoot::pin(&missing).is_err());
    }

    #[test]
    fn given_existing_target_file_when_publishing_then_overwrite_is_rejected_and_stage_is_cleaned()
    {
        // Arrange
        let dir = tempfile::tempdir().unwrap();
        let existing = dir.path().join("existing.txt");
        std::fs::write(&existing, b"original-content").unwrap();
        let root = WindowsRoot::pin(dir.path()).unwrap();

        // Act
        let (mut file, publication) = root
            .stage_file(&root.display().join("existing.txt"))
            .unwrap();
        file.write_all(b"new-content").unwrap();
        let result = publication.publish(&file, 11);
        drop(file);

        // Assert
        assert!(result.is_err());
        assert_eq!(std::fs::read(&existing).unwrap(), b"original-content");
        assert_eq!(std::fs::read_dir(dir.path()).unwrap().count(), 1);
    }
}
