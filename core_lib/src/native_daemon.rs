#[cfg(target_os = "linux")]
fn main() -> std::process::ExitCode {
    use std::os::unix::process::CommandExt;

    use rqs_lib::service::process::ServiceExit;
    match run() {
        Ok(ServiceExit::Stopped) => std::process::ExitCode::SUCCESS,
        Ok(ServiceExit::ReplaceExecutable) => {
            let error = std::process::Command::new("/usr/libexec/rquickshare-daemon")
                .args(std::env::args_os().skip(1))
                .exec();
            eprintln!("Cannot start the updated native daemon: {}", error.kind());
            std::process::ExitCode::FAILURE
        }
        Err(error) => {
            eprintln!("{error}");
            std::process::ExitCode::FAILURE
        }
    }
}

#[cfg(target_os = "linux")]
#[tokio::main]
async fn run(
) -> Result<rqs_lib::service::process::ServiceExit, rqs_lib::service::process::ProcessError> {
    use rqs_lib::service::process::*;
    use tokio_util::sync::CancellationToken;

    let args = Arguments::parse(std::env::args_os().skip(1))?;
    if args.help {
        println!("rquickshare-daemon [--check] [--settings PATH]\n--check validates existing settings without starting transports or changing files.");
        return Ok(ServiceExit::Stopped);
    }
    // Register both signals before any potentially waiting startup operation.
    let mut signals = ShutdownSignals::new()?;
    let legacy_override = args
        .settings
        .as_ref()
        .map(|path| read_settings(path))
        .transpose()?;
    if legacy_override
        .as_ref()
        .is_some_and(|settings| settings.visibility_recovered)
    {
        eprintln!("Saved visibility is invalid; receiving starts hidden. Choose a visibility setting in the application.");
    }
    if args.check {
        if legacy_override.is_none() {
            let (directory, legacy) = native_settings_paths()?;
            check_native_settings(&rqs_lib::service::native_settings::Store::new(
                directory, legacy,
            ))?;
        }
        println!("Settings checked; no service started.");
        return Ok(ServiceExit::Stopped);
    }
    rqs_lib::receiver_trace::event(rqs_lib::receiver_trace::Event::Start);
    let directory = runtime_directory()?;
    let _owner = LaunchGuard::acquire(&directory)?;
    let address = BusAddress::session(&directory)?;
    let stop = CancellationToken::new();
    let server = async {
        match legacy_override {
            Some(settings) => serve(settings, address, stop.clone())
                .await
                .map(|()| ServiceExit::Stopped),
            None => {
                let (directory, legacy) = native_settings_paths()?;
                serve_native_settings(directory, legacy, address, stop.clone()).await
            }
        }
    };
    tokio::pin!(server);
    tokio::select! {
        biased;
        signal = signals.wait() => {
            stop.cancel();
            let stopped = server.await;
            signal.and(stopped).map(|_| ServiceExit::Stopped)
        }
        result = &mut server => result,
    }
}

#[cfg(not(target_os = "linux"))]
fn main() -> std::process::ExitCode {
    eprintln!("The native daemon is available on Linux only.");
    std::process::ExitCode::FAILURE
}
