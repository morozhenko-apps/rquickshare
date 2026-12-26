//! Windows handle-anchored outgoing held-source storage for local NTFS.
//!
//! All `unsafe` Win32/NT calls are isolated inside this module, wrapped with
//! RAII `OwnedHandle` / `File` ownership, and documented with explicit `SAFETY`
//! invariants. Protocol-relative names never authorize reopening a path or
//! substituting another filesystem object after acquisition.

use std::collections::HashSet;
use std::ffi::OsStr;
use std::fmt;
use std::fs::File;
use std::io::{self, ErrorKind};
use std::mem::size_of;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::path::{Path, PathBuf};
use std::ptr::{null, null_mut};

use windows_sys::Wdk::Foundation::OBJECT_ATTRIBUTES;
use windows_sys::Wdk::Storage::FileSystem::{
    NtCreateFile, FILE_DIRECTORY_FILE, FILE_NON_DIRECTORY_FILE, FILE_OPEN, FILE_OPEN_REPARSE_POINT,
    FILE_SYNCHRONOUS_IO_NONALERT,
};
use windows_sys::Win32::Foundation::{
    GetLastError, ERROR_NO_MORE_FILES, HANDLE, INVALID_HANDLE_VALUE, NTSTATUS,
    OBJ_CASE_INSENSITIVE, UNICODE_STRING,
};
use windows_sys::Win32::Storage::FileSystem::{
    CreateFileW, FileFullDirectoryInfo, FileFullDirectoryRestartInfo, GetDriveTypeW,
    GetFileInformationByHandle, GetFileInformationByHandleEx, GetFileType,
    GetFinalPathNameByHandleW, GetVolumeInformationByHandleW, BY_HANDLE_FILE_INFORMATION,
    FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_NORMAL, FILE_ATTRIBUTE_REPARSE_POINT,
    FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_FULL_DIR_INFO,
    FILE_LIST_DIRECTORY, FILE_READ_ATTRIBUTES, FILE_READ_DATA, FILE_SHARE_DELETE, FILE_SHARE_READ,
    FILE_SHARE_WRITE, FILE_TRAVERSE, FILE_TYPE_DISK, OPEN_EXISTING, SYNCHRONIZE, VOLUME_NAME_DOS,
};
use windows_sys::Win32::System::IO::IO_STATUS_BLOCK;

use crate::file_reader::read_file_chunk;
use crate::platform::contracts::{SendSelectionContract, SendSourceFileContract};
use crate::platform::windows_name::{
    detect_case_insensitive_collisions, validate_windows_component,
};

const DRIVE_REMOTE: u32 = 4;
const DIR_ENUM_BUFFER_WORDS: usize = 2048; // 16 KiB u64-aligned buffer
const STATUS_OBJECT_NAME_NOT_FOUND: NTSTATUS = 0xC0000034_u32 as NTSTATUS;
const STATUS_ACCESS_DENIED: NTSTATUS = 0xC0000022_u32 as NTSTATUS;

#[derive(Clone, Copy, Debug)]
pub(crate) struct WindowsSelectionLimits {
    pub(crate) max_files: usize,
    pub(crate) max_entries: usize,
    pub(crate) max_depth: usize,
    pub(crate) max_bytes: u64,
}

impl Default for WindowsSelectionLimits {
    fn default() -> Self {
        Self {
            max_files: 256,
            max_entries: 4096,
            max_depth: 64,
            max_bytes: 1024 * 1024 * 1024 * 1024,
        }
    }
}

impl WindowsSelectionLimits {
    fn validate(self) -> io::Result<()> {
        if self.max_files == 0
            || self.max_entries == 0
            || self.max_depth == 0
            || self.max_bytes == 0
        {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Selection budgets must be nonzero",
            ));
        }
        Ok(())
    }
}

pub(crate) struct WindowsOpenedFile {
    file: File,
    relative_name: String,
    size: u64,
}

impl fmt::Debug for WindowsOpenedFile {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_struct("WindowsOpenedFile")
            .field("size", &self.size)
            .finish_non_exhaustive()
    }
}

impl SendSourceFileContract for WindowsOpenedFile {
    fn relative_name(&self) -> &str {
        &self.relative_name
    }

    fn size(&self) -> u64 {
        self.size
    }

    fn memory_bytes(&self) -> u64 {
        0
    }

    fn read_chunk_at(&self, offset: u64, buffer: &mut [u8]) -> io::Result<usize> {
        read_file_chunk(&self.file, self.size, offset, buffer)
    }
}

pub(crate) struct WindowsOpenedSelection {
    files: Vec<WindowsOpenedFile>,
    total_bytes: u64,
}

impl fmt::Debug for WindowsOpenedSelection {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_struct("WindowsOpenedSelection")
            .field("file_count", &self.files.len())
            .field("total_bytes", &self.total_bytes)
            .finish()
    }
}

impl SendSelectionContract for WindowsOpenedSelection {
    type File = WindowsOpenedFile;

    fn files(&self) -> &[Self::File] {
        &self.files
    }

    fn total_bytes(&self) -> u64 {
        self.total_bytes
    }

    fn supports_held_read_authority(&self) -> bool {
        true
    }
}

impl WindowsOpenedSelection {
    pub(crate) fn acquire(roots: &[PathBuf], limits: WindowsSelectionLimits) -> io::Result<Self> {
        limits.validate()?;
        if roots.is_empty() {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Selection contains no roots",
            ));
        }

        let mut collector = SelectionCollector {
            limits,
            entries_visited: 0,
            total_bytes: 0,
            files: Vec::new(),
        };
        let mut root_names = HashSet::with_capacity(roots.len());

        for root in roots {
            let name = root.file_name().and_then(OsStr::to_str).ok_or_else(|| {
                io::Error::new(ErrorKind::InvalidInput, "Root path has no valid UTF-8 name")
            })?;
            validate_windows_component(name)
                .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;
            if !root_names.insert(name.to_lowercase()) {
                return Err(io::Error::new(
                    ErrorKind::InvalidInput,
                    "Duplicate or case-colliding selected root name",
                ));
            }

            let handle = open_root_no_reparse(root)?;
            verify_local_ntfs(&handle)?;
            let info = get_file_info(&handle)?;
            if info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(io::Error::new(
                    ErrorKind::PermissionDenied,
                    "Reparse point source root is not allowed",
                ));
            }

            collector.visit_entry()?;
            if info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY != 0 {
                collector.walk_directory(&handle, name, 0)?;
            } else {
                collector.push_file(handle, name.to_owned())?;
            }
        }

        if collector.files.is_empty() {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Selection contains no regular files",
            ));
        }

        let all_names: Vec<&str> = collector
            .files
            .iter()
            .map(|f| f.relative_name.as_str())
            .collect();
        detect_case_insensitive_collisions(&all_names)
            .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;

        Ok(Self {
            files: collector.files,
            total_bytes: collector.total_bytes,
        })
    }
}

struct SelectionCollector {
    limits: WindowsSelectionLimits,
    entries_visited: usize,
    total_bytes: u64,
    files: Vec<WindowsOpenedFile>,
}

impl SelectionCollector {
    fn visit_entry(&mut self) -> io::Result<()> {
        if self.entries_visited >= self.limits.max_entries {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Selection entry budget exceeded",
            ));
        }
        self.entries_visited += 1;
        Ok(())
    }

    fn push_file(&mut self, handle: OwnedHandle, relative_name: String) -> io::Result<()> {
        if self.files.len() >= self.limits.max_files {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Selection file budget exceeded",
            ));
        }
        let file = File::from(handle);
        let metadata = file.metadata()?;
        if !metadata.is_file() {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Expected a regular file",
            ));
        }
        let size = metadata.len();
        if size > i64::MAX as u64 {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Source size exceeds protocol representation",
            ));
        }
        let next_total = self
            .total_bytes
            .checked_add(size)
            .filter(|sum| *sum <= self.limits.max_bytes)
            .ok_or_else(|| {
                io::Error::new(ErrorKind::InvalidInput, "Selection byte budget exceeded")
            })?;
        self.total_bytes = next_total;
        self.files.push(WindowsOpenedFile {
            file,
            relative_name,
            size,
        });
        Ok(())
    }

    fn walk_directory(
        &mut self,
        dir_handle: &OwnedHandle,
        prefix: &str,
        depth: usize,
    ) -> io::Result<()> {
        if depth >= self.limits.max_depth {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "Selection directory depth budget exceeded",
            ));
        }

        let entries = enumerate_directory_by_handle(dir_handle)?;
        for (name, attrs) in entries {
            if name == "." || name == ".." {
                continue;
            }
            self.visit_entry()?;
            if attrs & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(io::Error::new(
                    ErrorKind::PermissionDenied,
                    "Reparse point inside selected directory is not allowed",
                ));
            }
            validate_windows_component(&name)
                .map_err(|err| io::Error::new(ErrorKind::InvalidInput, err.to_string()))?;

            let child_relative = format!("{prefix}/{name}");
            let is_dir = attrs & FILE_ATTRIBUTE_DIRECTORY != 0;
            let (access, options) = if is_dir {
                (
                    FILE_LIST_DIRECTORY | FILE_TRAVERSE | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
                    FILE_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT,
                )
            } else {
                (
                    FILE_READ_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
                    FILE_NON_DIRECTORY_FILE
                        | FILE_OPEN_REPARSE_POINT
                        | FILE_SYNCHRONOUS_IO_NONALERT,
                )
            };

            let child = nt_open_relative(
                dir_handle.as_raw_handle(),
                &name,
                access,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                options,
            )?;
            let child_info = get_file_info(&child)?;
            if child_info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(io::Error::new(
                    ErrorKind::PermissionDenied,
                    "Reparse point detected after opening child handle",
                ));
            }

            if child_info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY != 0 {
                self.walk_directory(&child, &child_relative, depth + 1)?;
            } else {
                self.push_file(child, child_relative)?;
            }
        }
        Ok(())
    }
}

fn open_root_no_reparse(path: &Path) -> io::Result<OwnedHandle> {
    let mut wide: Vec<u16> = path.as_os_str().encode_wide().collect();
    if wide.contains(&0) {
        return Err(io::Error::new(
            ErrorKind::InvalidInput,
            "Path contains interior NUL",
        ));
    }
    wide.push(0);

    // FILE_READ_DATA (1) is identical to FILE_LIST_DIRECTORY (1) on Windows, so this
    // read-only mask works for both regular files and directory roots.
    let access = FILE_READ_DATA | FILE_TRAVERSE | FILE_READ_ATTRIBUTES | SYNCHRONIZE;
    let share = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
    let flags = FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT;

    // SAFETY: `wide` is a NUL-terminated UTF-16 buffer outliving the call; any valid
    // handle returned by `CreateFileW` is immediately wrapped in `OwnedHandle`.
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
    // SAFETY: `raw` is a newly opened valid kernel handle.
    Ok(unsafe { OwnedHandle::from_raw_handle(raw) })
}

fn enumerate_directory_by_handle(dir_handle: &OwnedHandle) -> io::Result<Vec<(String, u32)>> {
    let mut buffer = vec![0u64; DIR_ENUM_BUFFER_WORDS];
    let byte_len = (buffer.len() * size_of::<u64>()) as u32;
    let mut results = Vec::new();
    let mut first = true;

    loop {
        let info_class = if first {
            first = false;
            FileFullDirectoryRestartInfo
        } else {
            FileFullDirectoryInfo
        };

        // SAFETY: `dir_handle` is a valid owned directory handle and `buffer` is a
        // u64-aligned writable buffer of `byte_len` bytes.
        let ok = unsafe {
            GetFileInformationByHandleEx(
                dir_handle.as_raw_handle(),
                info_class,
                buffer.as_mut_ptr().cast(),
                byte_len,
            )
        };
        if ok == 0 {
            // SAFETY: `GetLastError` reads thread-local Win32 error state.
            let code = unsafe { GetLastError() };
            if code == ERROR_NO_MORE_FILES {
                break;
            }
            return Err(io::Error::from_raw_os_error(code as i32));
        }

        let base = buffer.as_ptr().cast::<u8>();
        let mut offset = 0usize;
        loop {
            if offset + size_of::<FILE_FULL_DIR_INFO>() > byte_len as usize {
                return Err(io::Error::new(
                    ErrorKind::InvalidData,
                    "Directory enumeration entry exceeded buffer bounds",
                ));
            }
            // SAFETY: `offset` is within `buffer` and aligned per Win32 `NextEntryOffset`
            // contract (8-byte aligned).
            let entry = unsafe { &*base.add(offset).cast::<FILE_FULL_DIR_INFO>() };
            let name_bytes = entry.FileNameLength as usize;
            let name_start = offset + core::mem::offset_of!(FILE_FULL_DIR_INFO, FileName);
            if name_bytes % 2 != 0 || name_start + name_bytes > byte_len as usize {
                return Err(io::Error::new(
                    ErrorKind::InvalidData,
                    "Directory entry filename exceeded buffer bounds",
                ));
            }
            let utf16_len = name_bytes / 2;
            // SAFETY: `name_start..name_start + name_bytes` lies within `buffer` and
            // is 2-byte aligned inside `FILE_FULL_DIR_INFO`.
            let name_slice = unsafe {
                core::slice::from_raw_parts(base.add(name_start).cast::<u16>(), utf16_len)
            };
            let name = String::from_utf16(name_slice).map_err(|_| {
                io::Error::new(
                    ErrorKind::InvalidInput,
                    "Directory entry has invalid UTF-16 filename",
                )
            })?;
            results.push((name, entry.FileAttributes));

            if entry.NextEntryOffset == 0 {
                break;
            }
            offset = offset
                .checked_add(entry.NextEntryOffset as usize)
                .ok_or_else(|| {
                    io::Error::new(ErrorKind::InvalidData, "Directory entry offset overflow")
                })?;
        }
    }

    Ok(results)
}

fn nt_open_relative(
    root_directory: HANDLE,
    single_component: &str,
    desired_access: u32,
    share_access: u32,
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

    // SAFETY: `object_attributes` borrows `object_name` which borrows `utf16` for the
    // full duration of `NtCreateFile`; `root_directory` is a valid open directory handle.
    let status = unsafe {
        NtCreateFile(
            &mut handle,
            desired_access,
            &object_attributes,
            &mut io_status,
            null(),
            FILE_ATTRIBUTE_NORMAL,
            share_access,
            FILE_OPEN,
            create_options,
            null(),
            0,
        )
    };
    if status < 0 {
        let kind = match status {
            STATUS_OBJECT_NAME_NOT_FOUND => ErrorKind::NotFound,
            STATUS_ACCESS_DENIED => ErrorKind::PermissionDenied,
            _ => ErrorKind::Other,
        };
        return Err(io::Error::new(
            kind,
            format!("NTSTATUS 0x{:08X}", status as u32),
        ));
    }
    if handle.is_null() || handle == INVALID_HANDLE_VALUE {
        return Err(io::Error::new(
            ErrorKind::Other,
            "NtCreateFile returned an invalid handle",
        ));
    }
    // SAFETY: `NtCreateFile` succeeded and returned a newly owned kernel handle.
    Ok(unsafe { OwnedHandle::from_raw_handle(handle) })
}

fn get_file_info(handle: &OwnedHandle) -> io::Result<BY_HANDLE_FILE_INFORMATION> {
    let mut info: BY_HANDLE_FILE_INFORMATION = unsafe { core::mem::zeroed() };
    // SAFETY: `handle` is a valid owned handle and `info` is writable.
    let ok = unsafe { GetFileInformationByHandle(handle.as_raw_handle(), &mut info) };
    if ok == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(info)
}

fn verify_local_ntfs(handle: &OwnedHandle) -> io::Result<()> {
    // SAFETY: `handle` is a valid owned handle.
    let file_type = unsafe { GetFileType(handle.as_raw_handle()) };
    if file_type != FILE_TYPE_DISK {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Source must reside on a local disk volume",
        ));
    }

    let mut fs_name = [0u16; 64];
    // SAFETY: `handle` is valid and `fs_name` is a writable 64-unit UTF-16 buffer.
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
            "Unable to query volume filesystem for source root",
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
            "Safe outgoing source storage currently requires local NTFS",
        ));
    }

    let mut final_path = [0u16; 512];
    // SAFETY: `handle` is valid and `final_path` is a writable 512-unit UTF-16 buffer.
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
    if final_str.starts_with(r"\\?\UNC\") || final_str.starts_with(r"\\") {
        return Err(io::Error::new(
            ErrorKind::Unsupported,
            "Network shares are not supported for safe outgoing source storage",
        ));
    }
    if let Some(drive_prefix) = final_str.strip_prefix(r"\\?\") {
        let bytes = drive_prefix.as_bytes();
        if bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
            let root_wide = [bytes[0] as u16, b':' as u16, b'\\' as u16, 0u16];
            // SAFETY: `root_wide` is a NUL-terminated UTF-16 drive root string.
            let drive_type = unsafe { GetDriveTypeW(root_wide.as_ptr()) };
            if drive_type == DRIVE_REMOTE {
                return Err(io::Error::new(
                    ErrorKind::Unsupported,
                    "Remote drives are not supported for safe outgoing source storage",
                ));
            }
        }
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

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
    fn given_windows_file_and_nested_directory_when_acquired_then_positioned_reads_succeed_at_zero_and_nonzero_offsets(
    ) {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let top_file = base.path().join("alpha.txt");
        let nested_dir = base.path().join("bundle");
        std::fs::create_dir_all(nested_dir.join("sub")).unwrap();
        std::fs::write(&top_file, b"0123456789abcdef-alpha").unwrap();
        std::fs::write(nested_dir.join("sub/beta.bin"), b"beta-payload").unwrap();

        // Act
        let selection = WindowsOpenedSelection::acquire(
            &[top_file, nested_dir],
            WindowsSelectionLimits::default(),
        )
        .unwrap();
        let alpha = selection
            .files()
            .iter()
            .find(|f| f.relative_name() == "alpha.txt")
            .unwrap();
        let beta = selection
            .files()
            .iter()
            .find(|f| f.relative_name() == "bundle/sub/beta.bin")
            .unwrap();
        let mut head = [0u8; 10];
        let head_n = alpha.read_chunk_at(0, &mut head).unwrap();
        let mut tail = [0u8; 16];
        let tail_n = alpha.read_chunk_at(10, &mut tail).unwrap();
        let mut beta_buf = [0u8; 16];
        let beta_n = beta.read_chunk_at(0, &mut beta_buf).unwrap();

        // Assert
        assert!(selection.supports_held_read_authority());
        assert_eq!(selection.files().len(), 2);
        assert_eq!(selection.total_bytes(), 22 + 12);
        assert_eq!(&head[..head_n], b"0123456789");
        assert_eq!(&tail[..tail_n], b"abcdef-alpha");
        assert_eq!(&beta_buf[..beta_n], b"beta-payload");
    }

    #[test]
    fn given_acquired_windows_source_when_path_is_replaced_on_disk_then_held_handle_reads_original_bytes(
    ) {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let path = base.path().join("pinned.bin");
        let original = b"original-held-source-bytes";
        std::fs::write(&path, original).unwrap();
        let selection =
            WindowsOpenedSelection::acquire(&[path.clone()], WindowsSelectionLimits::default())
                .unwrap();

        // Simulate TOCTOU replacement after acquisition (rename original away and create new file).
        let moved = base.path().join("pinned-moved.bin");
        std::fs::rename(&path, &moved).unwrap();
        std::fs::write(&path, b"REPLACED-CONTENT-MUST-NOT-BE-READ").unwrap();

        // Act
        let entry = &selection.files()[0];
        let mut buf = [0u8; 64];
        let n = entry.read_chunk_at(0, &mut buf).unwrap();

        // Assert
        assert_eq!(&buf[..n], original);
    }

    #[test]
    fn given_ntfs_junction_root_when_acquiring_windows_selection_then_reparse_point_is_rejected() {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let target = base.path().join("real");
        let junction = base.path().join("link_root");
        std::fs::create_dir(&target).unwrap();
        std::fs::write(target.join("a.txt"), b"data").unwrap();
        create_ntfs_junction(&junction, &target);

        // Act
        let result =
            WindowsOpenedSelection::acquire(&[junction], WindowsSelectionLimits::default());

        // Assert
        assert!(result.is_err());
        assert_eq!(result.err().unwrap().kind(), ErrorKind::PermissionDenied);
    }

    #[test]
    fn given_intermediate_ntfs_junction_inside_directory_when_acquiring_windows_selection_then_traversal_is_rejected(
    ) {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let selected = base.path().join("selected");
        let outside = base.path().join("outside");
        std::fs::create_dir(&selected).unwrap();
        std::fs::create_dir(&outside).unwrap();
        std::fs::write(outside.join("outside.txt"), b"outside").unwrap();
        create_ntfs_junction(&selected.join("jump"), &outside);

        // Act
        let result =
            WindowsOpenedSelection::acquire(&[selected], WindowsSelectionLimits::default());

        // Assert
        assert!(result.is_err());
        assert_eq!(result.err().unwrap().kind(), ErrorKind::PermissionDenied);
    }

    #[test]
    fn given_case_insensitive_duplicate_roots_or_over_limit_selection_when_acquiring_then_rejected()
    {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let dir_a = base.path().join("a");
        let dir_b = base.path().join("b");
        std::fs::create_dir(&dir_a).unwrap();
        std::fs::create_dir(&dir_b).unwrap();
        let f1 = dir_a.join("Report.txt");
        let f2 = dir_b.join("report.txt");
        std::fs::write(&f1, b"12345").unwrap();
        std::fs::write(&f2, b"67890").unwrap();

        // Act
        let dup_res =
            WindowsOpenedSelection::acquire(&[f1.clone(), f2], WindowsSelectionLimits::default());
        let over_budget = WindowsOpenedSelection::acquire(
            &[f1],
            WindowsSelectionLimits {
                max_bytes: 3,
                ..WindowsSelectionLimits::default()
            },
        );
        let empty_res = WindowsOpenedSelection::acquire(&[], WindowsSelectionLimits::default());

        // Assert
        assert!(dup_res.is_err());
        assert!(over_budget.is_err());
        assert!(empty_res.is_err());
    }
}
