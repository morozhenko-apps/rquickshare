//! Production diagnostic report helpers shared by `rquickshare-lan-diag`.

#[cfg(any(windows, target_os = "linux"))]
mod peer;
#[cfg(any(windows, target_os = "linux"))]
pub use peer::run as run_peer_session;

use std::net::{IpAddr, TcpListener};
use std::path::{Path, PathBuf};

use serde::Serialize;

use crate::platform::capabilities::{CapabilityKind, CapabilityResolution, CapabilitySet};
use crate::platform::contracts::ReceiveDestinationContract;
#[cfg(any(target_os = "linux", windows))]
use crate::platform::contracts::SendSelectionContract;
use crate::receive::ReceivePolicy;

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct DiagnosticRequest {
    pub check_receive_dir: Option<PathBuf>,
    pub check_send_sources: Vec<PathBuf>,
    pub check_lan: bool,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum CliAction {
    Help,
    Run {
        json: bool,
        request: DiagnosticRequest,
    },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct CapabilityEntry {
    pub capability: String,
    pub available: bool,
    pub unavailable_reason: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct ReceiveDirCheck {
    pub pinned: bool,
    pub safe_publication_supported: bool,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct SendSourceCheck {
    pub acquired: bool,
    pub held_read_authority: bool,
    pub file_count: usize,
    pub total_bytes: u64,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct LanReadinessCheck {
    pub loopback_tcp_bind_ok: bool,
    pub ipv4_non_loopback_count: usize,
    pub ipv6_non_loopback_count: usize,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct DiagnosticReport {
    pub target_os: String,
    pub target_arch: String,
    pub experimental_feature: bool,
    pub lan_eligible: bool,
    pub can_admit_file_receive: bool,
    pub can_admit_file_send: bool,
    pub capabilities: Vec<CapabilityEntry>,
    pub receive_dir_check: Option<ReceiveDirCheck>,
    pub send_source_check: Option<SendSourceCheck>,
    pub lan_readiness_check: Option<LanReadinessCheck>,
}

pub fn cli_usage() -> &'static str {
    "Usage: rquickshare-lan-diag [--json] [--check-receive-dir <path>] [--check-send-source <path>]... [--check-lan]\nInteractive acceptance (Linux / Windows): --peer-discover | --peer-receive <directory> | --peer-send-text <IPv4:port> <text> | --peer-send-files <IPv4:port> <paths>..."
}

pub fn parse_cli_args<I, S>(args: I) -> Result<CliAction, String>
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    let mut json = false;
    let mut request = DiagnosticRequest::default();
    let mut iter = args.into_iter();

    while let Some(arg) = iter.next() {
        match arg.as_ref() {
            "--json" => json = true,
            "--check-receive-dir" => match iter.next() {
                Some(path) => request.check_receive_dir = Some(PathBuf::from(path.as_ref())),
                None => return Err("--check-receive-dir requires a directory path".to_owned()),
            },
            "--check-send-source" => match iter.next() {
                Some(path) => request
                    .check_send_sources
                    .push(PathBuf::from(path.as_ref())),
                None => {
                    return Err("--check-send-source requires a file or directory path".to_owned())
                }
            },
            "--check-lan" => request.check_lan = true,
            "--help" | "-h" => return Ok(CliAction::Help),
            other => return Err(format!("Unknown argument: {other}")),
        }
    }

    Ok(CliAction::Run { json, request })
}

pub fn build_diagnostic_report(check_receive_dir: Option<&Path>) -> DiagnosticReport {
    build_diagnostic_report_with_request(&DiagnosticRequest {
        check_receive_dir: check_receive_dir.map(Path::to_path_buf),
        check_send_sources: Vec::new(),
        check_lan: false,
    })
}

pub fn build_diagnostic_report_with_request(request: &DiagnosticRequest) -> DiagnosticReport {
    let caps = CapabilitySet::unprobed_for_current_target();
    let capabilities = CapabilityKind::ALL
        .iter()
        .map(|kind| match caps.status(*kind) {
            CapabilityResolution::Available => CapabilityEntry {
                capability: format!("{kind:?}"),
                available: true,
                unavailable_reason: None,
            },
            CapabilityResolution::Unavailable(reason) => CapabilityEntry {
                capability: format!("{kind:?}"),
                available: false,
                unavailable_reason: Some(format!("{reason:?}")),
            },
        })
        .collect();

    let receive_dir_check = request.check_receive_dir.as_deref().map(|path| {
        let policy = ReceivePolicy::new(Some(path.to_path_buf()));
        match policy.snapshot().pin() {
            Ok(root) => ReceiveDirCheck {
                pinned: true,
                safe_publication_supported: root.supports_safe_publication(),
                error: None,
            },
            Err(err) => ReceiveDirCheck {
                pinned: false,
                safe_publication_supported: false,
                error: Some(err.kind().to_string()),
            },
        }
    });

    let send_source_check = if request.check_send_sources.is_empty() {
        None
    } else {
        Some(probe_send_sources(&request.check_send_sources))
    };

    let lan_readiness_check = if request.check_lan {
        Some(probe_lan_readiness())
    } else {
        None
    };

    DiagnosticReport {
        target_os: std::env::consts::OS.to_owned(),
        target_arch: std::env::consts::ARCH.to_owned(),
        experimental_feature: cfg!(feature = "experimental"),
        lan_eligible: caps.lan_eligible(),
        can_admit_file_receive: caps.can_admit_file_receive(),
        can_admit_file_send: caps.can_admit_file_send(),
        capabilities,
        receive_dir_check,
        send_source_check,
        lan_readiness_check,
    }
}

pub fn report_checks_passed(report: &DiagnosticReport) -> bool {
    if let Some(check) = &report.receive_dir_check {
        if !check.pinned || !check.safe_publication_supported {
            return false;
        }
    }
    if let Some(check) = &report.send_source_check {
        if !check.acquired || !check.held_read_authority {
            return false;
        }
    }
    if let Some(check) = &report.lan_readiness_check {
        if !check.loopback_tcp_bind_ok
            || check.error.is_some()
            || check.ipv4_non_loopback_count == 0
        {
            return false;
        }
    }
    true
}

fn probe_send_sources(paths: &[PathBuf]) -> SendSourceCheck {
    #[cfg(target_os = "linux")]
    {
        match crate::file_source::OpenedSelection::acquire(
            paths,
            crate::file_source::SelectionLimits::default(),
        ) {
            Ok(selection) => SendSourceCheck {
                acquired: true,
                held_read_authority: selection.supports_held_read_authority(),
                file_count: selection.files().len(),
                total_bytes: selection.total_bytes(),
                error: None,
            },
            Err(err) => SendSourceCheck {
                acquired: false,
                held_read_authority: false,
                file_count: 0,
                total_bytes: 0,
                error: Some(err.kind().to_string()),
            },
        }
    }

    #[cfg(windows)]
    {
        match crate::platform::windows_source::WindowsOpenedSelection::acquire(
            paths,
            crate::platform::windows_source::WindowsSelectionLimits::default(),
        ) {
            Ok(selection) => SendSourceCheck {
                acquired: true,
                held_read_authority: selection.supports_held_read_authority(),
                file_count: selection.files().len(),
                total_bytes: selection.total_bytes(),
                error: None,
            },
            Err(err) => SendSourceCheck {
                acquired: false,
                held_read_authority: false,
                file_count: 0,
                total_bytes: 0,
                error: Some(err.kind().to_string()),
            },
        }
    }

    #[cfg(not(any(target_os = "linux", windows)))]
    {
        let _ = paths;
        SendSourceCheck {
            acquired: false,
            held_read_authority: false,
            file_count: 0,
            total_bytes: 0,
            error: Some("UnsupportedOs".to_owned()),
        }
    }
}

fn probe_lan_readiness() -> LanReadinessCheck {
    let mut error: Option<String> = None;
    let loopback_tcp_bind_ok = match TcpListener::bind("127.0.0.1:0") {
        Ok(listener) => {
            drop(listener);
            true
        }
        Err(err) => {
            error = Some(err.kind().to_string());
            false
        }
    };

    let (ipv4_non_loopback_count, ipv6_non_loopback_count) = match if_addrs::get_if_addrs() {
        Ok(interfaces) => {
            let mut v4 = 0usize;
            let mut v6 = 0usize;
            for iface in interfaces {
                match iface.addr.ip() {
                    IpAddr::V4(ip) if !ip.is_loopback() => v4 += 1,
                    IpAddr::V6(ip) if !ip.is_loopback() => v6 += 1,
                    _ => {}
                }
            }
            (v4, v6)
        }
        Err(err) => {
            if error.is_none() {
                error = Some(err.kind().to_string());
            }
            (0, 0)
        }
    };

    LanReadinessCheck {
        loopback_tcp_bind_ok,
        ipv4_non_loopback_count,
        ipv6_non_loopback_count,
        error,
    }
}

pub fn format_human_report(report: &DiagnosticReport) -> String {
    let mut out = String::new();
    out.push_str(&format!(
        "rquickshare-lan-diag target={}-{} experimental={}\n",
        report.target_os, report.target_arch, report.experimental_feature
    ));
    out.push_str(&format!(
        "lan_eligible={} can_admit_file_receive={} can_admit_file_send={}\n",
        report.lan_eligible, report.can_admit_file_receive, report.can_admit_file_send
    ));
    for entry in &report.capabilities {
        match &entry.unavailable_reason {
            Some(reason) => out.push_str(&format!(
                "  {}: unavailable ({})\n",
                entry.capability, reason
            )),
            None => out.push_str(&format!("  {}: available\n", entry.capability)),
        }
    }
    if let Some(check) = &report.receive_dir_check {
        out.push_str(&format!(
            "receive_dir_check: pinned={} safe_publication={} error={:?}\n",
            check.pinned, check.safe_publication_supported, check.error
        ));
    }
    if let Some(check) = &report.send_source_check {
        out.push_str(&format!(
            "send_source_check: acquired={} held_read_authority={} files={} bytes={} error={:?}\n",
            check.acquired,
            check.held_read_authority,
            check.file_count,
            check.total_bytes,
            check.error
        ));
    }
    if let Some(check) = &report.lan_readiness_check {
        out.push_str(&format!(
            "lan_readiness_check: loopback_tcp_bind_ok={} ipv4_non_loopback={} ipv6_non_loopback={} error={:?}\n",
            check.loopback_tcp_bind_ok,
            check.ipv4_non_loopback_count,
            check.ipv6_non_loopback_count,
            check.error
        ));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn given_valid_and_missing_send_sources_when_probed_then_report_reflects_contract_and_exit_gate(
    ) {
        // Arrange
        let base = tempfile::tempdir().unwrap();
        let file_a = base.path().join("alpha.txt");
        let nested_dir = base.path().join("folder");
        std::fs::create_dir(&nested_dir).unwrap();
        std::fs::write(&file_a, b"hello").unwrap();
        std::fs::write(nested_dir.join("beta.bin"), b"1234567").unwrap();
        let missing = base.path().join("does-not-exist.bin");

        // Act
        let ok_report = build_diagnostic_report_with_request(&DiagnosticRequest {
            check_receive_dir: None,
            check_send_sources: vec![file_a, nested_dir],
            check_lan: false,
        });
        let missing_report = build_diagnostic_report_with_request(&DiagnosticRequest {
            check_receive_dir: None,
            check_send_sources: vec![missing],
            check_lan: false,
        });

        // Assert
        let ok_check = ok_report.send_source_check.as_ref().unwrap();
        if cfg!(any(target_os = "linux", windows)) {
            assert!(ok_check.acquired);
            assert!(ok_check.held_read_authority);
            assert_eq!(ok_check.file_count, 2);
            assert_eq!(ok_check.total_bytes, 12);
            assert!(ok_check.error.is_none());
            assert!(report_checks_passed(&ok_report));
        } else {
            assert!(!ok_check.acquired);
            assert!(!report_checks_passed(&ok_report));
        }

        let bad_check = missing_report.send_source_check.as_ref().unwrap();
        assert!(!bad_check.acquired);
        assert!(!bad_check.held_read_authority);
        assert_eq!(bad_check.file_count, 0);
        assert_eq!(bad_check.total_bytes, 0);
        assert!(bad_check.error.is_some());
        assert!(!report_checks_passed(&missing_report));
    }

    #[test]
    fn given_lan_readiness_probe_when_executed_then_loopback_binds_and_json_omits_raw_ip_addresses()
    {
        // Arrange
        let request = DiagnosticRequest {
            check_receive_dir: None,
            check_send_sources: Vec::new(),
            check_lan: true,
        };

        // Act
        let report = build_diagnostic_report_with_request(&request);
        let json = serde_json::to_string(&report).unwrap();
        let human = format_human_report(&report);

        // Assert
        let lan = report.lan_readiness_check.as_ref().unwrap();
        assert!(lan.loopback_tcp_bind_ok);
        assert_eq!(
            report_checks_passed(&report),
            lan.error.is_none() && lan.ipv4_non_loopback_count > 0
        );
        assert!(json.contains("\"loopback_tcp_bind_ok\":true"));
        assert!(json.contains("\"ipv4_non_loopback_count\""));
        assert!(json.contains("\"ipv6_non_loopback_count\""));
        assert!(!json.contains("127.0.0.1"));
        assert!(human.contains("lan_readiness_check: loopback_tcp_bind_ok=true"));
    }

    #[test]
    fn given_lan_diag_cli_args_when_parsed_then_flags_repeatable_sources_and_errors_are_handled() {
        // Arrange & Act
        let parsed = parse_cli_args([
            "--json",
            "--check-receive-dir",
            "/tmp/recv",
            "--check-send-source",
            "/tmp/a.txt",
            "--check-send-source",
            "/tmp/dir",
            "--check-lan",
        ])
        .unwrap();
        let help = parse_cli_args(["--help"]).unwrap();
        let unknown = parse_cli_args(["--bogus"]);
        let missing_recv = parse_cli_args(["--check-receive-dir"]);
        let missing_send = parse_cli_args(["--check-send-source"]);

        // Assert
        assert_eq!(
            parsed,
            CliAction::Run {
                json: true,
                request: DiagnosticRequest {
                    check_receive_dir: Some(PathBuf::from("/tmp/recv")),
                    check_send_sources: vec![
                        PathBuf::from("/tmp/a.txt"),
                        PathBuf::from("/tmp/dir")
                    ],
                    check_lan: true,
                },
            }
        );
        assert_eq!(help, CliAction::Help);
        assert!(unknown.is_err());
        assert!(missing_recv.is_err());
        assert!(missing_send.is_err());
    }

    #[test]
    fn given_failed_requested_checks_when_evaluated_then_report_checks_passed_returns_false() {
        // Arrange
        let base = build_diagnostic_report(None);
        let mut failed_lan = base.clone();
        failed_lan.lan_readiness_check = Some(LanReadinessCheck {
            loopback_tcp_bind_ok: false,
            ipv4_non_loopback_count: 0,
            ipv6_non_loopback_count: 0,
            error: Some("permission denied".to_owned()),
        });
        let mut failed_send = base.clone();
        failed_send.send_source_check = Some(SendSourceCheck {
            acquired: true,
            held_read_authority: false,
            file_count: 1,
            total_bytes: 4,
            error: None,
        });

        // Act / Assert
        assert!(report_checks_passed(&base));
        assert!(!report_checks_passed(&failed_lan));
        failed_lan
            .lan_readiness_check
            .as_mut()
            .unwrap()
            .loopback_tcp_bind_ok = true;
        assert!(!report_checks_passed(&failed_lan));
        failed_lan.lan_readiness_check.as_mut().unwrap().error = None;
        assert!(!report_checks_passed(&failed_lan));
        failed_lan
            .lan_readiness_check
            .as_mut()
            .unwrap()
            .ipv4_non_loopback_count = 1;
        assert!(report_checks_passed(&failed_lan));
        assert!(!report_checks_passed(&failed_send));
    }
}
