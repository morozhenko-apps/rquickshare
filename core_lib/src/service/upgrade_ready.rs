//! Verify the package-owned readiness receipt without contacting a user manager.

use std::fs::{File, Metadata, OpenOptions};
use std::io::{self, Read};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;

use sha2::{Digest, Sha256};

const PATHS: [&str; 4] = [
    "usr/share/rquickshare-native/ready-v1.sha256",
    "var/lib/rquickshare-native/ready-v1.sha256",
    "usr/bin/rquickshare",
    "usr/libexec/rquickshare-daemon",
];
const MAX_MANIFEST: u64 = 256;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Identity {
    dev: u64,
    inode: u64,
    size: u64,
    modified: (i64, i64),
    changed: (i64, i64),
    mode: u32,
    uid: u32,
}
impl Identity {
    fn from_metadata(metadata: &Metadata) -> Self {
        Self {
            dev: metadata.dev(),
            inode: metadata.ino(),
            size: metadata.len(),
            modified: (metadata.mtime(), metadata.mtime_nsec()),
            changed: (metadata.ctime(), metadata.ctime_nsec()),
            mode: metadata.mode(),
            uid: metadata.uid(),
        }
    }
}

/// The verified result is cached only for an exact, unchanged set of file
/// identities. IO failures and changed paths are always rechecked on a later pass.
#[derive(Default)]
pub struct PackageReadinessProbe {
    cached: Option<([Identity; 4], bool)>,
}
impl PackageReadinessProbe {
    /// Call from a blocking worker, not a GUI event loop.
    pub fn ready(&mut self) -> bool {
        self.check_at(Path::new("/"), 0).unwrap_or(false)
    }

    fn check_at(&mut self, root: &Path, owner: u32) -> io::Result<bool> {
        let mut files = Vec::with_capacity(PATHS.len());
        for (index, relative) in PATHS.iter().enumerate() {
            let file = OpenOptions::new()
                .read(true)
                .custom_flags(
                    (rustix::fs::OFlags::NOFOLLOW
                        | rustix::fs::OFlags::NONBLOCK
                        | rustix::fs::OFlags::CLOEXEC)
                        .bits() as i32,
                )
                .open(root.join(relative))?;
            let metadata = file.metadata()?;
            if !metadata.is_file()
                || metadata.uid() != owner
                || metadata.mode() & 0o022 != 0
                || metadata.nlink() != 1
                || (index >= 2 && metadata.mode() & 0o111 == 0)
                || (index < 2 && (metadata.len() > MAX_MANIFEST || metadata.mode() & 0o111 != 0))
            {
                return Ok(false);
            }
            files.push((file, Identity::from_metadata(&metadata)));
        }
        let identities = [files[0].1, files[1].1, files[2].1, files[3].1];
        if let Some((cached, value)) = self.cached {
            if cached == identities && paths_unchanged(root, &identities) {
                return Ok(value);
            }
        }
        let manifest = read_manifest(&mut files[0].0)?;
        let receipt = read_manifest(&mut files[1].0)?;
        let ready = if manifest == receipt {
            match header(&manifest) {
                Some(version) => {
                    let desktop = hash_worker(&mut files[2].0)?;
                    let daemon = hash_worker(&mut files[3].0)?;
                    manifest
                        == format!(
                            "rquickshare-ready-v1 {version}\n{desktop}  {}\n{daemon}  {}\n",
                            PATHS[2], PATHS[3]
                        )
                        .as_bytes()
                }
                None => false,
            }
        } else {
            false
        };
        if !paths_unchanged(root, &identities) {
            self.cached = None;
            return Ok(false);
        }
        self.cached = Some((identities, ready));
        Ok(ready)
    }
}

/// Only running package workers watch for a completed replacement. The bounded
/// blocking verification runs independently of the session event owner.
pub struct ReplacementMonitor {
    updates: tokio::sync::watch::Receiver<bool>,
    stop: tokio_util::sync::CancellationToken,
    worker: Option<tokio::task::JoinHandle<()>>,
}
impl ReplacementMonitor {
    pub fn spawn(runtime: &tokio::runtime::Handle, installed: &'static Path) -> Option<Self> {
        if !super::process::running_packaged_worker(installed) {
            return None;
        }
        Some(Self::spawn_verifier(runtime, move |probe| {
            super::process::packaged_executable_replaced(installed) && probe.ready()
        }))
    }

    fn spawn_verifier(
        runtime: &tokio::runtime::Handle,
        verify: impl Fn(&mut PackageReadinessProbe) -> bool + Send + Sync + 'static,
    ) -> Self {
        let verify = std::sync::Arc::new(verify);
        let (sender, updates) = tokio::sync::watch::channel(false);
        let stop = tokio_util::sync::CancellationToken::new();
        let cancel = stop.clone();
        let worker = runtime.spawn(async move {
            let mut probe = PackageReadinessProbe::default();
            let mut interval = tokio::time::interval(std::time::Duration::from_secs(10));
            interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            loop {
                tokio::select! { biased;
                    _ = cancel.cancelled() => break,
                    _ = interval.tick() => {}
                }
                let verify = verify.clone();
                let Ok((returned, ready)) = tokio::task::spawn_blocking(move || {
                    let ready = verify(&mut probe);
                    (probe, ready)
                })
                .await
                else {
                    break;
                };
                probe = returned;
                // Notify even if unchanged: an idle boundary may appear later.
                sender.send_replace(ready);
            }
        });
        Self {
            updates,
            stop,
            worker: Some(worker),
        }
    }

    /// The latest completed verification is usable only while its owner is alive.
    /// Both workers recheck the package before executing its installed binary.
    pub(super) fn replacement_ready(&self) -> bool {
        self.updates.has_changed().is_ok() && *self.updates.borrow()
    }

    #[cfg(test)]
    pub(super) fn from_test_receiver(updates: tokio::sync::watch::Receiver<bool>) -> Self {
        Self {
            updates,
            stop: tokio_util::sync::CancellationToken::new(),
            worker: None,
        }
    }

    pub fn subscribe(&self) -> tokio::sync::watch::Receiver<bool> {
        self.updates.clone()
    }

    pub async fn next(&mut self) -> Option<bool> {
        self.updates.changed().await.ok()?;
        Some(*self.updates.borrow_and_update())
    }

    pub async fn close(mut self) {
        self.stop.cancel();
        if let Some(worker) = self.worker.take() {
            let _ = worker.await;
        }
    }
}
impl Drop for ReplacementMonitor {
    fn drop(&mut self) {
        self.stop.cancel();
    }
}

fn paths_unchanged(root: &Path, identities: &[Identity; 4]) -> bool {
    PATHS.iter().zip(identities).all(|(relative, expected)| {
        root.join(relative)
            .symlink_metadata()
            .is_ok_and(|metadata| {
                metadata.is_file() && Identity::from_metadata(&metadata) == *expected
            })
    })
}

fn read_manifest(file: &mut File) -> io::Result<Vec<u8>> {
    let mut bytes = Vec::new();
    file.take(MAX_MANIFEST + 1).read_to_end(&mut bytes)?;
    Ok(bytes)
}

fn header(manifest: &[u8]) -> Option<&str> {
    let text = std::str::from_utf8(manifest).ok()?;
    let version = text
        .split_once('\n')?
        .0
        .strip_prefix("rquickshare-ready-v1 ")?;
    let (semver, revision) = version.split_once('-')?;
    let parts: Vec<_> = semver.split('.').collect();
    let valid_number = |value: &str| {
        !value.is_empty()
            && value.bytes().all(|byte| byte.is_ascii_digit())
            && (value == "0" || !value.starts_with('0'))
    };
    if parts.len() != 3
        || !parts.iter().all(|part| valid_number(part))
        || !valid_number(revision)
        || revision == "0"
    {
        return None;
    }
    Some(version)
}

fn hash_worker(file: &mut File) -> io::Result<String> {
    let mut digest = Sha256::new();
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let count = file.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        digest.update(&buffer[..count]);
    }
    Ok(format!("{:x}", digest.finalize()))
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::os::unix::fs::{symlink, PermissionsExt};

    use super::*;

    fn fixture() -> tempfile::TempDir {
        let root = tempfile::tempdir().unwrap();
        for relative in PATHS {
            let path = root.path().join(relative);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
        }
        for (index, relative) in PATHS[2..].iter().enumerate() {
            let path = root.path().join(relative);
            fs::write(&path, format!("fixture worker {index}")).unwrap();
            fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
        }
        publish(root.path(), "1.0.3-1");
        root
    }
    fn publish(root: &Path, version: &str) {
        let text = format!(
            "rquickshare-ready-v1 {version}\n{:x}  {}\n{:x}  {}\n",
            Sha256::digest(fs::read(root.join(PATHS[2])).unwrap()),
            PATHS[2],
            Sha256::digest(fs::read(root.join(PATHS[3])).unwrap()),
            PATHS[3]
        );
        for relative in PATHS[..2].iter() {
            fs::write(root.join(relative), &text).unwrap();
            fs::set_permissions(root.join(relative), fs::Permissions::from_mode(0o644)).unwrap();
        }
    }
    fn ready(probe: &mut PackageReadinessProbe, root: &Path) -> bool {
        probe
            .check_at(root, rustix::process::geteuid().as_raw())
            .unwrap_or(false)
    }
    #[tokio::test(start_paused = true)]
    async fn given_partial_package_when_monitor_revisits_then_receipt_changes_and_join_are_observed(
    ) {
        let root = fixture();
        let path = root.path().to_path_buf();
        let receipt = root.path().join(PATHS[1]);
        let valid = fs::read(&receipt).unwrap();
        fs::remove_file(&receipt).unwrap();
        let mut monitor =
            ReplacementMonitor::spawn_verifier(&tokio::runtime::Handle::current(), move |probe| {
                ready(probe, &path)
            });
        assert_eq!(monitor.next().await, Some(false));
        fs::write(&receipt, valid).unwrap();
        fs::set_permissions(&receipt, fs::Permissions::from_mode(0o644)).unwrap();
        tokio::time::advance(std::time::Duration::from_secs(10)).await;
        assert_eq!(monitor.next().await, Some(true));
        tokio::time::advance(std::time::Duration::from_secs(10)).await;
        assert_eq!(monitor.next().await, Some(true)); // retry at the next idle boundary
        fs::write(root.path().join(PATHS[2]), b"next incomplete generation").unwrap();
        tokio::time::advance(std::time::Duration::from_secs(10)).await;
        assert_eq!(monitor.next().await, Some(false));
        let mut updates = monitor.subscribe();
        updates.borrow_and_update();
        monitor.close().await;
        assert!(updates.changed().await.is_err());
    }

    #[test]
    fn given_verified_pair_when_receipt_and_workers_are_unchanged_then_probe_is_ready() {
        let root = fixture();
        let mut probe = PackageReadinessProbe::default();
        assert!(ready(&mut probe, root.path()));
        assert!(ready(&mut probe, root.path()));
    }
    #[test]
    fn given_partial_or_replaced_generation_when_readiness_is_checked_then_never_accept_old_receipt(
    ) {
        let root = fixture();
        let mut probe = PackageReadinessProbe::default();
        assert!(ready(&mut probe, root.path()));
        let prior = fs::read(root.path().join(PATHS[1])).unwrap();
        fs::write(root.path().join(PATHS[2]), b"replacement desktop").unwrap();
        assert!(!ready(&mut probe, root.path()));
        fs::write(root.path().join(PATHS[3]), b"replacement daemon").unwrap();
        publish(root.path(), "1.0.4-1");
        fs::write(root.path().join(PATHS[1]), prior).unwrap();
        assert!(!ready(&mut probe, root.path()));
        publish(root.path(), "1.0.4-1");
        assert!(ready(&mut probe, root.path()));
    }
    #[test]
    fn given_each_missing_or_untrusted_file_when_probed_then_not_ready() {
        for relative in PATHS {
            let root = fixture();
            let mut probe = PackageReadinessProbe::default();
            let path = root.path().join(relative);
            assert!(ready(&mut probe, root.path()));
            let data = fs::read(&path).unwrap();
            fs::remove_file(&path).unwrap();
            assert!(!ready(&mut probe, root.path()));
            let alternate = root.path().join("alternate");
            fs::write(&alternate, &data).unwrap();
            symlink(&alternate, &path).unwrap();
            assert!(!ready(&mut probe, root.path()));
            fs::remove_file(&path).unwrap();
            fs::write(&path, data).unwrap();
            fs::set_permissions(&path, fs::Permissions::from_mode(0o777)).unwrap();
            assert!(!ready(&mut probe, root.path()));
        }
    }
    #[test]
    fn given_matching_but_malformed_manifest_and_receipt_when_probed_then_not_ready() {
        for invalid in [
            "",
            "rquickshare-ready-v1 debug\n",
            "rquickshare-ready-v1 1.0.3-0\n",
            "rquickshare-ready-v1 1.0.3-1\nextra\n",
        ] {
            let root = fixture();
            for relative in &PATHS[..2] {
                fs::write(root.path().join(relative), invalid).unwrap();
            }
            assert!(!ready(&mut PackageReadinessProbe::default(), root.path()));
        }
        let root = fixture();
        let mut probe = PackageReadinessProbe::default();
        assert!(!probe
            .check_at(
                root.path(),
                rustix::process::geteuid().as_raw().wrapping_add(1)
            )
            .unwrap_or(false));
    }
}
