//! Portable Windows filename and relative-path validation.
//!
//! Enforces Windows-specific safety rules across all targets so name validation
//! and case-insensitive collision detection are unit-testable on Linux and macOS
//! as well as enforced at runtime on Windows.

use std::collections::HashSet;
use std::fmt;

const MAX_COMPONENT_UTF16: usize = 255;
const MAX_RELATIVE_PATH_UTF16: usize = 32_767;

const RESERVED_DEVICE_NAMES: [&str; 22] = [
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8",
    "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
];

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum WindowsNameError {
    Empty,
    TooLongUtf16,
    ControlCharacter,
    ForbiddenCharacter,
    AlternateDataStream,
    TraversalComponent,
    UncOrDevicePrefix,
    TrailingDotOrSpace,
    ReservedDeviceName,
    CaseInsensitiveCollision,
}

impl fmt::Display for WindowsNameError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Invalid Windows destination name: {self:?}")
    }
}

impl std::error::Error for WindowsNameError {}

/// Validate a single Windows filename or directory component.
pub(crate) fn validate_windows_component(component: &str) -> Result<(), WindowsNameError> {
    if component.is_empty() {
        return Err(WindowsNameError::Empty);
    }
    if component == "." || component == ".." {
        return Err(WindowsNameError::TraversalComponent);
    }
    if component.contains(':') {
        return Err(WindowsNameError::AlternateDataStream);
    }
    if component.contains('/') || component.contains('\\') {
        return Err(WindowsNameError::TraversalComponent);
    }
    for ch in component.chars() {
        if (ch as u32) <= 0x1F || ch == '\u{7F}' {
            return Err(WindowsNameError::ControlCharacter);
        }
        if matches!(ch, '<' | '>' | '"' | '|' | '?' | '*') {
            return Err(WindowsNameError::ForbiddenCharacter);
        }
    }
    if component.ends_with('.') || component.ends_with(' ') {
        return Err(WindowsNameError::TrailingDotOrSpace);
    }
    if component.encode_utf16().count() > MAX_COMPONENT_UTF16 {
        return Err(WindowsNameError::TooLongUtf16);
    }
    if is_reserved_device_name(component) {
        return Err(WindowsNameError::ReservedDeviceName);
    }
    Ok(())
}

/// Validate a protocol-relative path (separated by `/`) for Windows NTFS storage.
pub(crate) fn validate_windows_relative_path(
    relative: &str,
) -> Result<Vec<&str>, WindowsNameError> {
    if relative.is_empty() {
        return Err(WindowsNameError::Empty);
    }
    if relative.starts_with("\\\\")
        || relative.starts_with("//")
        || relative.starts_with('/')
        || relative.starts_with('\\')
    {
        return Err(WindowsNameError::UncOrDevicePrefix);
    }
    if has_drive_prefix(relative) {
        return Err(WindowsNameError::UncOrDevicePrefix);
    }
    if relative.contains('\\') {
        return Err(WindowsNameError::TraversalComponent);
    }
    if relative.contains(':') {
        return Err(WindowsNameError::AlternateDataStream);
    }
    if relative.encode_utf16().count() > MAX_RELATIVE_PATH_UTF16 {
        return Err(WindowsNameError::TooLongUtf16);
    }

    let mut components = Vec::new();
    for segment in relative.split('/') {
        validate_windows_component(segment)?;
        components.push(segment);
    }
    if components.is_empty() {
        return Err(WindowsNameError::Empty);
    }
    Ok(components)
}

/// Reject any case-insensitive collision across a batch of validated relative paths.
pub(crate) fn detect_case_insensitive_collisions(names: &[&str]) -> Result<(), WindowsNameError> {
    let mut seen = HashSet::with_capacity(names.len());
    for name in names {
        let components = validate_windows_relative_path(name)?;
        let normalized = components
            .into_iter()
            .map(str::to_lowercase)
            .collect::<Vec<_>>()
            .join("/");
        if !seen.insert(normalized) {
            return Err(WindowsNameError::CaseInsensitiveCollision);
        }
    }
    Ok(())
}

fn has_drive_prefix(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

fn is_reserved_device_name(component: &str) -> bool {
    // Windows treats reserved names as devices even when followed by an extension
    // or trailing spaces before the dot (e.g. "CON.txt", "nul .tar.gz").
    let stem = component
        .split('.')
        .next()
        .unwrap_or(component)
        .trim_end_matches(' ');
    RESERVED_DEVICE_NAMES
        .iter()
        .any(|reserved| stem.eq_ignore_ascii_case(reserved))
}

/// Returns the ASCII drive letter of a local DOS drive path.
///
/// Accepts the extended local form returned by GetFinalPathNameByHandleW with
/// VOLUME_NAME_DOS (\\?\X:\...) and the plain form (X:\...). UNC paths
/// (\\?\UNC\server\share\..., \\server\share\...), the device
/// namespace (\\.\...), volume-GUID paths and any other form return None so
/// callers reject them fail-closed.
pub(crate) fn local_dos_drive_letter(final_path: &str) -> Option<u8> {
    let bytes = final_path.as_bytes();
    let rest = if bytes.starts_with(br"\\?\") {
        &bytes[4..]
    } else if bytes.starts_with(br"\\") {
        return None;
    } else {
        bytes
    };
    if rest.len() >= 3 && rest[0].is_ascii_alphabetic() && rest[1] == b':' && rest[2] == b'\\' {
        Some(rest[0])
    } else {
        None
    }
}
