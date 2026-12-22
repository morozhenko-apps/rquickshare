//! Private-broker regression for activation during delayed service startup.
use std::sync::Arc;

use futures::StreamExt;
use tokio::sync::{mpsc, Barrier};

use super::*;
use crate::service::{
    bus::{
        tests::{Harness, PrivateBus},
        SelectionBus,
    },
    client::{
        desktop::{DesktopClient, DesktopServer, PreparationGate},
        NativeClient,
    },
};

async fn exercise(desktop: bool) {
    // All clients are real. Only the external systemd manager is simulated;
    // an explicit barrier holds service admission instead of guessing a delay.
    let bus = if desktop {
        PrivateBus::with_desktop_activation()
    } else {
        PrivateBus::with_systemd_activation()
    };
    let manager = bus.client().await;
    manager
        .request_name("org.freedesktop.systemd1")
        .await
        .unwrap();
    let rule = zbus::MatchRule::builder()
        .msg_type(zbus::message::Type::Signal)
        .sender(BROKER)
        .unwrap()
        .path(PATH)
        .unwrap()
        .interface("org.freedesktop.systemd1.Activator")
        .unwrap()
        .member("ActivationRequest")
        .unwrap()
        .build();
    let mut requests = zbus::MessageStream::for_match_rule(rule, &manager, Some(8))
        .await
        .unwrap();
    const CLIENTS: usize = 4;
    let barrier = Arc::new(Barrier::new(CLIENTS + 2));
    let (activated, mut observed) = mpsc::channel(CLIENTS);
    let cancel = CancellationToken::new();
    let mut tasks = Vec::new();
    for _ in 0..CLIENTS {
        let start = barrier.clone();
        let stream = bus.socket().await;
        let done = activated.clone();
        let address = bus.address_for_test();
        tasks.push(tokio::spawn(async move {
            start.wait().await;
            if desktop {
                activate_desktop(stream, CancellationToken::new())
                    .await
                    .unwrap();
            } else {
                activate_daemon(stream, CancellationToken::new())
                    .await
                    .unwrap();
            }
            done.send(()).await.unwrap();
            // The authenticated SDK connection, not the broker reply alone,
            // must establish readiness. No transfer or selection is replayed.
            let stream = crate::service::process::BusAddress::parse(&address)
                .unwrap()
                .connect()
                .await
                .unwrap();
            if desktop {
                let mut client = DesktopClient::connect(stream).await.unwrap();
                client.show().await.unwrap();
                client.close().await.unwrap();
            } else {
                let mut client = NativeClient::connect(stream).await.unwrap();
                assert!(client.read_state().await.is_ok());
                client.close().await.unwrap();
            }
        }));
    }
    drop(activated);
    let start = barrier.clone();
    let stream = bus.socket().await;
    let cancelled = cancel.clone();
    let mut cancelled_task = tokio::spawn(async move {
        start.wait().await;
        if desktop {
            activate_desktop(stream, cancelled).await
        } else {
            activate_daemon(stream, cancelled).await
        }
    });
    barrier.wait().await;
    let request = tokio::select! {
        request = requests.next() => request.unwrap().unwrap(),
        result = &mut cancelled_task => panic!("Activation completed before service ownership: {result:?}"),
    };
    checked(&request).unwrap();
    let expected = if desktop {
        "rquickshare-desktop.service"
    } else {
        "rquickshare-daemon.service"
    };
    assert_eq!(request.body().deserialize::<String>().unwrap(), expected);
    assert!(matches!(
        observed.try_recv(),
        Err(mpsc::error::TryRecvError::Empty)
    ));
    // Cancel only one launch while the owner is absent; the others must not
    // be cancelled and no extra user-service instance should be created.
    cancel.cancel();
    assert_eq!(
        cancelled_task.await.unwrap(),
        Err(ActivationError::Cancelled)
    );
    drop(requests);
    if desktop {
        let server =
            DesktopServer::connect_optional(bus.socket().await, None, PreparationGate::new())
                .await
                .unwrap();
        let updates = server.handle().subscribe();
        for _ in 0..CLIENTS {
            observed.recv().await.unwrap();
        }
        for task in tasks {
            task.await.unwrap();
        }
        assert_eq!(updates.borrow().show_revision, CLIENTS as u64);
        server.close().await.unwrap();
    } else {
        // Acquire the well-known name but hold the actual service loop.
        // Early clients may connect, but cannot complete the SDK handshake yet.
        let selection_bus = SelectionBus::connect(bus.socket().await).await.unwrap();
        for _ in 0..CLIENTS {
            observed.recv().await.unwrap();
        }
        assert!(tasks.iter().all(|task| !task.is_finished()));
        let host = Harness::start(selection_bus);
        for task in tasks {
            task.await.unwrap();
        }
        assert_eq!(host.finish().await.1, Ok(()));
    }
    manager.close().await.unwrap();
}

#[tokio::test]
async fn concurrent_cold_launches_wait_for_authenticated_service_readiness() {
    crate::service::client::tests::scenario(async {
        exercise(false).await;
        exercise(true).await;
    })
    .await;
}
