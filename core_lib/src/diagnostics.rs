//! Production diagnostic report helpers shared by `rquickshare-lan-diag`.

use std::path::Path;

use serde::Serialize;

use crate::platform::capabilities::{CapabilityKind, CapabilityResolution, CapabilitySet};
use crate::platform::contracts::ReceiveDestinationContract;
use crate::receive::ReceivePolicy;

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct CapabilityEntry {
    pub capability: String,
    pub available: bool,
    pub unavailable_reason: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct ReceiveDirCheck {
    pub path: String,
    pub pinned: bool,
    pub safe_publication_supported: bool,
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
}

pub fn build_diagnostic_report(check_receive_dir: Option<&Path>) -> DiagnosticReport {
    let caps = CapabilitySet::for_current_target();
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

    let receive_dir_check = check_receive_dir.map(|path| {
        let policy = ReceivePolicy::new(Some(path.to_path_buf()));
        match policy.snapshot().pin() {
            Ok(root) => ReceiveDirCheck {
                path: path.display().to_string(),
                pinned: true,
                safe_publication_supported: root.supports_safe_publication(),
                error: None,
            },
            Err(err) => ReceiveDirCheck {
                path: path.display().to_string(),
                pinned: false,
                safe_publication_supported: false,
                error: Some(err.kind().to_string()),
            },
        }
    });

    DiagnosticReport {
        target_os: std::env::consts::OS.to_owned(),
        target_arch: std::env::consts::ARCH.to_owned(),
        experimental_feature: cfg!(feature = "experimental"),
        lan_eligible: caps.lan_eligible(),
        can_admit_file_receive: caps.can_admit_file_receive(),
        can_admit_file_send: caps.can_admit_file_send(),
        capabilities,
        receive_dir_check,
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
    out
}
