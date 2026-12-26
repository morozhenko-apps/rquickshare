//! Platform helpers and internal service/storage/capability contracts.
//!
//! Positioned file IO is shared across Unix and Windows targets while keeping
//! Linux defaults on `FileExt`. Stage 2 platform contracts define the internal
//! boundaries for capabilities, storage, settings persistence, and single-owner
//! service commands/events behind the existing Linux adapters.

use std::fs::File;
use std::io;

#[cfg(windows)]
use std::io::ErrorKind;

#[allow(dead_code)]
pub(crate) mod capabilities;
#[allow(dead_code)]
pub(crate) mod contracts;
#[allow(dead_code)]
pub(crate) mod windows_name;
#[cfg(windows)]
#[allow(dead_code)]
pub(crate) mod windows_source;

#[cfg(test)]
mod tests;

pub(crate) fn read_at(file: &File, buffer: &mut [u8], offset: u64) -> io::Result<usize> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::FileExt;
        FileExt::read_at(file, buffer, offset)
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::FileExt;
        FileExt::seek_read(file, buffer, offset)
    }
}

pub(crate) fn write_all_at(file: &File, buffer: &[u8], offset: u64) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::FileExt;
        FileExt::write_all_at(file, buffer, offset)
    }
    #[cfg(windows)]
    {
        write_all_at_windows(file, buffer, offset)
    }
}

#[cfg(windows)]
fn write_all_at_windows(file: &File, mut buffer: &[u8], mut offset: u64) -> io::Result<()> {
    use std::os::windows::fs::FileExt;

    while !buffer.is_empty() {
        match FileExt::seek_write(file, buffer, offset) {
            Ok(0) => {
                return Err(io::Error::new(
                    ErrorKind::WriteZero,
                    "failed to write whole buffer",
                ));
            }
            Ok(written) => {
                buffer = &buffer[written..];
                offset = offset.checked_add(written as u64).ok_or_else(|| {
                    io::Error::new(ErrorKind::InvalidInput, "file offset overflow")
                })?;
            }
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(error) => return Err(error),
        }
    }
    Ok(())
}
