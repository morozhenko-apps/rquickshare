//! Permanent dev/QA LAN diagnostic host calling production `core_lib` directly.

use std::path::PathBuf;
use std::process::ExitCode;

use rqs_lib::diagnostics::{build_diagnostic_report, format_human_report};

fn main() -> ExitCode {
    let mut json = false;
    let mut check_dir: Option<PathBuf> = None;
    let mut args = std::env::args().skip(1);

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--json" => json = true,
            "--check-receive-dir" => match args.next() {
                Some(path) => check_dir = Some(PathBuf::from(path)),
                None => {
                    eprintln!("--check-receive-dir requires a directory path");
                    return ExitCode::from(2);
                }
            },
            "--help" | "-h" => {
                println!("Usage: rquickshare-lan-diag [--json] [--check-receive-dir <path>]");
                return ExitCode::SUCCESS;
            }
            other => {
                eprintln!("Unknown argument: {other}");
                return ExitCode::from(2);
            }
        }
    }

    let report = build_diagnostic_report(check_dir.as_deref());
    if json {
        match serde_json::to_string_pretty(&report) {
            Ok(rendered) => println!("{rendered}"),
            Err(err) => {
                eprintln!("Failed to serialize diagnostic report: {err}");
                return ExitCode::FAILURE;
            }
        }
    } else {
        print!("{}", format_human_report(&report));
    }

    if let Some(check) = &report.receive_dir_check {
        if !check.pinned || !check.safe_publication_supported {
            return ExitCode::FAILURE;
        }
    }
    ExitCode::SUCCESS
}
