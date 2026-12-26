//! Stage 4A Windows per-user host and pre-stabilization evaluation IPC.
//!
//! The protocol and session state machine are portable so Linux unit tests
//! exercise framing, versioning, correlation, bounded backpressure, reconnect,
//! and restart invariants directly. All Win32 named-pipe and ACL code is
//! isolated in `#[cfg(windows)] pub mod pipe`.

pub mod protocol;
pub mod session;

#[cfg(windows)]
pub mod pipe;

#[cfg(test)]
mod tests;
