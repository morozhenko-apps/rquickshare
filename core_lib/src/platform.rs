//! Positioned file IO shared by the library.
//!
//! Unix keeps `FileExt` reads and writes, which do not move the file cursor.
//! Windows uses the standard positioned calls. Linux defaults stay on the Unix path.

use std::fs::File;
use std::io;

#[cfg(windows)]
use std::io::ErrorKind;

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
