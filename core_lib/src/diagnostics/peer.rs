//! Interactive, single-operation native LAN acceptance client.

use std::{io, net::SocketAddrV4, path::PathBuf, time::Duration};

use anyhow::{anyhow, bail, Result};
use tokio::sync::{broadcast, oneshot};

use crate::{
    channel::TransferType,
    sessions::{details::DetailsStatus, SessionControl, SessionEvent, SessionSnapshot},
    OutboundPayload, SendInfo, State, Visibility, RQS,
};

const PEER_TIMEOUT: Duration = Duration::from_secs(300);
const CONSENT_TIMEOUT: Duration = Duration::from_secs(60);

#[derive(Debug)]
enum Action {
    Discover,
    Receive(PathBuf),
    Send(SocketAddrV4, OutboundPayload),
}

fn parse(args: &[String]) -> Result<Action> {
    match args {
        [cmd] if cmd == "--peer-discover" => Ok(Action::Discover),
        [cmd, dir] if cmd == "--peer-receive" => Ok(Action::Receive(dir.into())),
        [cmd, addr, text] if cmd == "--peer-send-text" && !text.is_empty() => Ok(Action::Send(
            addr.parse()?,
            OutboundPayload::Text(text.clone()),
        )),
        [cmd, addr, files @ ..] if cmd == "--peer-send-files" && !files.is_empty() => {
            let paths = files.iter().map(PathBuf::from).collect::<Vec<_>>();
            #[cfg(windows)]
            let payload = OutboundPayload::windows_files(&paths)?;
            #[cfg(target_os = "linux")]
            let payload = OutboundPayload::OpenedFiles(std::sync::Arc::new(
                crate::file_source::OpenedSelection::acquire(
                    &paths,
                    crate::file_source::SelectionLimits::default(),
                )?,
            ));
            Ok(Action::Send(addr.parse()?, payload))
        }
        _ => bail!("Invalid peer command"),
    }
}

async fn discover(core: &mut RQS) -> Result<()> {
    let (tx, mut rx) = broadcast::channel(128);
    core.discovery(tx).await?;
    let deadline = tokio::time::sleep(Duration::from_secs(10));
    tokio::pin!(deadline);
    let mut routes = std::collections::BTreeMap::new();
    loop {
        tokio::select! {
            _ = &mut deadline => break,
            observation = rx.recv() => {
                let observation = observation?;
                if observation.present == Some(false) {
                    routes.remove(&observation.fullname);
                } else if routes.len() < 128 || routes.contains_key(&observation.fullname) {
                    routes.insert(observation.fullname.clone(), observation);
                }
            }
        }
    }
    // These are interactive local results, not diagnostic JSON or CI telemetry.
    for route in routes.values() {
        if let (Some(ip), Some(port)) = (&route.ip, &route.port) {
            if let Ok(addr) = format!("{ip}:{port}").parse::<SocketAddrV4>() {
                println!("{:?} {addr}", route.name.as_deref().unwrap_or("Unknown"));
            }
        }
    }
    Ok(())
}

async fn consent() -> bool {
    let (tx, rx) = oneshot::channel();
    // A detached bounded reader avoids blocking runtime shutdown on stdin.
    std::thread::spawn(move || {
        use io::{BufRead, Read};
        let mut line = Vec::new();
        let _ = io::stdin().lock().take(32).read_until(b'\n', &mut line);
        let _ = tx.send(matches!(line.as_slice(), b"accept\n" | b"accept\r\n"));
    });
    matches!(
        tokio::time::timeout(CONSENT_TIMEOUT, rx).await,
        Ok(Ok(true))
    )
}

fn ready_consent(snapshot: &SessionSnapshot) -> bool {
    snapshot.state == State::WaitingForUserConsent
        && snapshot.consent.is_some()
        && snapshot.details.status == DetailsStatus::Ready
        && snapshot.details.valid(true)
}

async fn wait_for_consent(
    control: &mut SessionControl,
    shown: &SessionSnapshot,
    answer: impl std::future::Future<Output = bool>,
) -> Result<Option<bool>> {
    tokio::pin!(answer);
    loop {
        let current = control.snapshot();
        if crate::sessions::terminal(&current.state) {
            return Ok(None);
        }
        if current.consent != shown.consent {
            control.cancel();
            bail!("Consent is no longer current");
        }
        if !ready_consent(&current) || !current.details.same_description(&shown.details) {
            return Ok(Some(false));
        }
        tokio::select! {
            biased;
            changed = control.changed() => { changed?; }
            accept = &mut answer => return Ok(Some(accept)),
        }
    }
}

async fn wait_transfer(mut control: SessionControl) -> Result<()> {
    let mut responded = false;
    let mut shown_pin = false;
    loop {
        let snapshot = control.snapshot();
        if snapshot.direction == TransferType::Outbound
            && !shown_pin
            && !snapshot.details.pin.is_empty()
        {
            println!("Verification code {:?}", snapshot.details.pin);
            shown_pin = true;
        }
        if snapshot.direction == TransferType::Inbound && !responded {
            if let Some(token) = snapshot.consent {
                let decision = if ready_consent(&snapshot) {
                    println!(
                        "Incoming {:?} from {:?}, {} bytes, {} files, verification code {:?}. Type accept to receive.",
                        snapshot.details.kind, snapshot.details.sender, snapshot.details.total_bytes,
                        snapshot.details.files.len(), snapshot.details.pin
                    );
                    for file in snapshot.details.files.iter() {
                        println!("  {:?}: {} bytes", file.name, file.size);
                    }
                    wait_for_consent(&mut control, &snapshot, consent()).await?
                } else {
                    Some(false)
                };
                if let Some(accept) = decision {
                    let receipt = if accept {
                        control.respond_to_displayed(token, 1, snapshot.details.clone())
                    } else {
                        control.respond(token, 1, false)
                    };
                    let result = match receipt {
                        Ok(receipt) => receipt.wait().await,
                        Err(error) => Err(error),
                    };
                    if let Err(error) = result {
                        if !crate::sessions::terminal(&control.snapshot().state) {
                            control.cancel();
                            return Err(error.into());
                        }
                    }
                }
                responded = true;
                continue;
            }
        }
        if crate::sessions::terminal(&snapshot.state) {
            println!("Transfer outcome: {:?}", snapshot.state);
            if snapshot.state != State::Finished {
                bail!("Transfer did not finish");
            }
            if let Some(text) = &snapshot.received_text {
                println!("Received text: {:?}", text.text());
            }
            return Ok(());
        }
        control.changed().await?;
    }
}

async fn receive(core: &mut RQS, sender: &crate::managed::ManagedSender) -> Result<()> {
    let mut events = sender.sessions().subscribe_fresh()?;
    core.change_visibility(Visibility::Temporarily)?;
    println!("Waiting for one incoming transfer.");
    loop {
        if let SessionEvent::Opened(control) = events.recv().await? {
            if control.snapshot().direction == TransferType::Inbound {
                core.change_visibility(Visibility::Invisible)?;
                return wait_transfer(control).await;
            }
        }
    }
}

pub async fn run(args: &[String]) -> Result<()> {
    if cfg!(all(windows, feature = "experimental")) {
        bail!("Build the Windows peer client without default features");
    }
    let action = parse(args)?;
    #[cfg(windows)]
    let _owner = {
        use crate::windows_host::pipe::{
            build_per_user_sddl, current_user_identity, default_mutex_name,
            SecurityDescriptorGuard, SingleInstanceGuard,
        };
        let identity = current_user_identity()?;
        let sd = SecurityDescriptorGuard::from_sddl(&build_per_user_sddl(&identity.sid_string))?;
        SingleInstanceGuard::acquire(&default_mutex_name(&identity.sid_string), &sd)?
    };
    #[cfg(target_os = "linux")]
    let _owner = crate::service::process::LaunchGuard::acquire(
        &crate::service::process::runtime_directory()?,
    )?;
    let destination = if let Action::Receive(dir) = &action {
        let policy = crate::receive::ReceivePolicy::new(Some(dir.clone()));
        policy.snapshot().pin()?;
        Some(dir.clone())
    } else {
        None
    };
    let mut core = RQS::new(Visibility::Invisible, None, destination);
    let (sender, _) = core.run_managed().await?;
    let operation = async {
        match action {
            Action::Discover => discover(&mut core).await,
            Action::Receive(_) => receive(&mut core, &sender).await,
            Action::Send(addr, ob) => {
                let transfer = sender.try_send(SendInfo {
                    id: format!("diag-{:032x}", rand::random::<u128>()),
                    name: "Selected peer".into(),
                    addr: addr.to_string(),
                    ob,
                })?;
                let outcome = wait_transfer(transfer.session()).await;
                transfer.wait_released().await?;
                outcome
            }
        }
    };
    let result = tokio::select! {
        result = tokio::time::timeout(PEER_TIMEOUT, operation) => result.map_err(|_| anyhow!("Peer operation timed out")).and_then(|r| r),
        _ = tokio::signal::ctrl_c() => Err(anyhow!("Peer operation cancelled")),
    };
    core.stop().await;
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn pending_consent_stops_at_remote_terminal_state() {
        use crate::sessions::{
            details::{PayloadKind, TransferDetails},
            SessionHub,
        };
        let hub = SessionHub::new(1).unwrap();
        let mut lease = hub
            .open(
                TransferType::Inbound,
                None,
                tokio_util::sync::CancellationToken::new(),
            )
            .unwrap();
        lease.observe_details(
            &State::WaitingForUserConsent,
            TransferDetails {
                kind: PayloadKind::Text,
                status: DetailsStatus::Ready,
                sender: "Peer".into(),
                pin: "1234".into(),
                total_bytes: 4,
                ..Default::default()
            },
        );
        let mut control = lease.control();
        let shown = control.snapshot();
        let (entered_tx, entered_rx) = oneshot::channel::<()>();
        let response = async move {
            entered_tx.send(()).unwrap();
            std::future::pending::<bool>().await
        };
        let (decision, ()) = tokio::time::timeout(Duration::from_secs(5), async {
            tokio::join!(wait_for_consent(&mut control, &shown, response), async {
                entered_rx.await.unwrap();
                lease.observe_details(&State::Cancelled, TransferDetails::default());
            })
        })
        .await
        .expect("Terminal state must interrupt prompt");
        assert_eq!(decision.unwrap(), None);
    }

    #[tokio::test]
    async fn changed_description_declines_without_waiting_for_input() {
        use crate::sessions::{
            details::{PayloadKind, TransferDetails},
            SessionHub,
        };
        let hub = SessionHub::new(1).unwrap();
        let mut lease = hub
            .open(
                TransferType::Inbound,
                None,
                tokio_util::sync::CancellationToken::new(),
            )
            .unwrap();
        let mut details = TransferDetails {
            kind: PayloadKind::Text,
            status: DetailsStatus::Ready,
            sender: "Peer".into(),
            pin: "1234".into(),
            total_bytes: 4,
            ..Default::default()
        };
        lease.observe_details(&State::WaitingForUserConsent, details.clone());
        let mut control = lease.control();
        let shown = control.snapshot();
        details.total_bytes = 5;
        lease.observe_details(&State::WaitingForUserConsent, details);
        assert_eq!(
            tokio::time::timeout(
                Duration::from_secs(5),
                wait_for_consent(&mut control, &shown, std::future::pending())
            )
            .await
            .unwrap()
            .unwrap(),
            Some(false)
        );
        assert!(control
            .respond_to_displayed(shown.consent.unwrap(), 1, shown.details)
            .is_err());
    }

    #[test]
    fn rejects_missing_or_invalid_peer_commands() {
        for args in [
            vec!["--peer-send-files", "127.0.0.1:42"],
            vec!["--peer-send-text", "host:42", "hello"],
            vec!["--peer-send-text", "127.0.0.1:42", ""],
            vec!["--peer-receive"],
            vec!["--peer-discover", "extra"],
        ] {
            assert!(parse(&args.into_iter().map(str::to_owned).collect::<Vec<_>>()).is_err());
        }
    }
}
