//! Permanent dev/QA LAN diagnostic host calling production `core_lib` directly.

use std::process::ExitCode;

use rqs_lib::diagnostics::{
    build_diagnostic_report_with_request, cli_usage, format_human_report, parse_cli_args,
    report_checks_passed, CliAction,
};

fn main() -> ExitCode {
    let (json, request) = match parse_cli_args(std::env::args().skip(1)) {
        Ok(CliAction::Help) => {
            println!("{}", cli_usage());
            return ExitCode::SUCCESS;
        }
        Ok(CliAction::Run { json, request }) => (json, request),
        Err(err) => {
            eprintln!("{err}");
            eprintln!("{}", cli_usage());
            return ExitCode::from(2);
        }
    };

    let report = build_diagnostic_report_with_request(&request);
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

    if report_checks_passed(&report) {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}
