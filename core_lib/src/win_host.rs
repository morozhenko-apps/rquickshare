//! Per-user Windows desktop host binary (`rquickshare-win-host`).

use std::process::ExitCode;

#[cfg(windows)]
fn main() -> ExitCode {
    use rqs_lib::windows_host::pipe::{
        build_per_user_sddl, current_user_identity, default_mutex_name, default_pipe_name,
        serve_named_pipe_sync, SecurityDescriptorGuard, SingleInstanceGuard,
    };
    use rqs_lib::windows_host::session::HostController;
    use std::sync::{Arc, Mutex};

    let mut pipe_override: Option<String> = None;
    let mut mutex_override: Option<String> = None;
    let mut smoke_self_check = false;
    let mut args = std::env::args().skip(1);

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--pipe-name" => match args.next() {
                Some(v) => pipe_override = Some(v),
                None => {
                    eprintln!("--pipe-name requires a value");
                    return ExitCode::from(2);
                }
            },
            "--mutex-name" => match args.next() {
                Some(v) => mutex_override = Some(v),
                None => {
                    eprintln!("--mutex-name requires a value");
                    return ExitCode::from(2);
                }
            },
            "--smoke-self-check" => smoke_self_check = true,
            "--help" | "-h" => {
                println!(
                    "Usage: rquickshare-win-host [--pipe-name <name>] [--mutex-name <name>] [--smoke-self-check]"
                );
                return ExitCode::SUCCESS;
            }
            other => {
                eprintln!("Unknown argument: {other}");
                return ExitCode::from(2);
            }
        }
    }

    if smoke_self_check {
        let identity = match current_user_identity() {
            Ok(id) => id,
            Err(err) => {
                eprintln!("Failed to query user identity: {err}");
                return ExitCode::FAILURE;
            }
        };
        let sddl = build_per_user_sddl(&identity.sid_string);
        let sd = match SecurityDescriptorGuard::from_sddl(&sddl) {
            Ok(sd) => sd,
            Err(err) => {
                eprintln!("Failed to build per-user security descriptor: {err}");
                return ExitCode::FAILURE;
            }
        };
        let mutex_name = mutex_override.unwrap_or_else(|| default_mutex_name(&identity.sid_string));
        if let Err(err) = SingleInstanceGuard::acquire(&mutex_name, &sd) {
            eprintln!("Single-instance check failed: {err}");
            return ExitCode::FAILURE;
        }
        let pipe_name = pipe_override.unwrap_or_else(|| default_pipe_name(&identity.sid_string));
        println!("rquickshare-win-host smoke-self-check ok pipe={pipe_name}");
        return ExitCode::SUCCESS;
    }

    let controller = Arc::new(Mutex::new(HostController::new()));
    match serve_named_pipe_sync(
        pipe_override.as_deref(),
        mutex_override.as_deref(),
        controller,
    ) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("rquickshare-win-host exited with error: {err}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(not(windows))]
fn main() -> ExitCode {
    eprintln!("rquickshare-win-host is only supported on Windows");
    ExitCode::FAILURE
}
