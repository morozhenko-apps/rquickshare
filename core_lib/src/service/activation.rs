//! Explicit installed-daemon activation. Never owns or stops the shared process.
use tokio::net::UnixStream;
use tokio_util::sync::CancellationToken;
use zbus::{zvariant::OwnedValue, Connection, Message};

use super::bus::{connection_builder, SERVICE};
const BROKER: &str = "org.freedesktop.DBus";
const PATH: &str = "/org/freedesktop/DBus";

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ActivationError {
    Unavailable,
    Unsupported,
    Protocol,
    Cancelled,
}
/// A bounded diagnostic; never contains broker text, peer identifiers or paths.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ActivationStage {
    Connect,
    InitialOwner,
    Capability,
    Start,
    ActivatedOwner,
    ValidateOwner,
    VerifyUid,
    ConfirmOwner,
    Close,
    Cancelled,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ActivationFailure {
    pub stage: ActivationStage,
    pub kind: ActivationError,
}
impl ActivationFailure {
    fn new(stage: ActivationStage, kind: ActivationError) -> Self {
        Self { stage, kind }
    }
}
impl std::fmt::Display for ActivationFailure {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "D-Bus activation: {:?}/{:?}", self.stage, self.kind)
    }
}
trait Broker: Sync {
    fn owner(
        &self,
    ) -> impl std::future::Future<Output = Result<Option<String>, ActivationError>> + Send;
    fn uid(
        &self,
        owner: &str,
    ) -> impl std::future::Future<Output = Result<u32, ActivationError>> + Send;
    fn supported(&self) -> impl std::future::Future<Output = Result<bool, ActivationError>> + Send;
    fn start(&self) -> impl std::future::Future<Output = Result<u32, ActivationError>> + Send;
}
struct Bus<'a> {
    connection: &'a Connection,
    target: &'static str,
}
fn checked(reply: &Message) -> Result<(), ActivationError> {
    if reply
        .header()
        .sender()
        .is_none_or(|name| name.as_str() != BROKER)
        || !reply.data().fds().is_empty()
    {
        return Err(ActivationError::Protocol);
    }
    Ok(())
}
// Classify only fixed broker error names; never surface the message or arbitrary names.
fn broker_error(name: &str) -> ActivationError {
    match name {
        "org.freedesktop.DBus.Error.UnknownMethod"
        | "org.freedesktop.DBus.Error.UnknownInterface" => ActivationError::Unsupported,
        "org.freedesktop.DBus.Error.InvalidArgs"
        | "org.freedesktop.DBus.Error.InvalidSignature" => ActivationError::Protocol,
        _ => ActivationError::Unavailable,
    }
}
impl Bus<'_> {
    async fn call<B: serde::Serialize + zbus::zvariant::Type>(
        &self,
        interface: &str,
        member: &str,
        body: &B,
    ) -> Result<Message, ActivationError> {
        match self
            .connection
            .call_method(Some(BROKER), PATH, Some(interface), member, body)
            .await
        {
            Ok(reply) => {
                checked(&reply)?;
                Ok(reply)
            }
            Err(zbus::Error::MethodError(name, _, reply)) => {
                checked(&reply)?;
                Err(broker_error(name.as_str()))
            }
            Err(_) => Err(ActivationError::Unavailable),
        }
    }
}
impl Broker for Bus<'_> {
    async fn owner(&self) -> Result<Option<String>, ActivationError> {
        match self
            .connection
            .call_method(
                Some(BROKER),
                PATH,
                Some(BROKER),
                "GetNameOwner",
                &self.target,
            )
            .await
        {
            Ok(reply) => {
                checked(&reply)?;
                reply
                    .body()
                    .deserialize()
                    .map(Some)
                    .map_err(|_| ActivationError::Protocol)
            }
            Err(zbus::Error::MethodError(name, _, reply)) => {
                checked(&reply)?;
                if name.as_str() == "org.freedesktop.DBus.Error.NameHasNoOwner" {
                    Ok(None)
                } else {
                    Err(broker_error(name.as_str()))
                }
            }
            Err(_) => Err(ActivationError::Unavailable),
        }
    }
    async fn uid(&self, owner: &str) -> Result<u32, ActivationError> {
        self.call(BROKER, "GetConnectionUnixUser", &owner)
            .await?
            .body()
            .deserialize()
            .map_err(|_| ActivationError::Protocol)
    }
    async fn supported(&self) -> Result<bool, ActivationError> {
        let reply = self
            .call(
                "org.freedesktop.DBus.Properties",
                "Get",
                &(BROKER, "Features"),
            )
            .await?;
        let value: OwnedValue = reply
            .body()
            .deserialize()
            .map_err(|_| ActivationError::Protocol)?;
        let features = Vec::<String>::try_from(value).map_err(|_| ActivationError::Protocol)?;
        Ok(features
            .iter()
            .any(|feature| feature == "SystemdActivation"))
    }
    async fn start(&self) -> Result<u32, ActivationError> {
        self.call(BROKER, "StartServiceByName", &(self.target, 0u32))
            .await?
            .body()
            .deserialize()
            .map_err(|_| ActivationError::Protocol)
    }
}
async fn ensure_detailed(broker: &impl Broker) -> Result<(), ActivationFailure> {
    use ActivationError::*;
    use ActivationStage as Stage;
    let at = |stage| move |kind| ActivationFailure::new(stage, kind);
    let owner = match broker.owner().await.map_err(at(Stage::InitialOwner))? {
        Some(owner) => owner,
        None => {
            if !broker.supported().await.map_err(at(Stage::Capability))? {
                return Err(at(Stage::Capability)(Unsupported));
            }
            if !(1..=2).contains(&broker.start().await.map_err(at(Stage::Start))?) {
                return Err(at(Stage::Start)(Protocol));
            }
            broker
                .owner()
                .await
                .map_err(at(Stage::ActivatedOwner))?
                .ok_or_else(|| at(Stage::ActivatedOwner)(Unavailable))?
        }
    };
    zbus::names::UniqueName::try_from(owner.as_str())
        .map_err(|_| at(Stage::ValidateOwner)(Protocol))?;
    if broker.uid(&owner).await.map_err(at(Stage::VerifyUid))?
        != rustix::process::geteuid().as_raw()
    {
        return Err(at(Stage::VerifyUid)(Protocol));
    }
    if broker
        .owner()
        .await
        .map_err(at(Stage::ConfirmOwner))?
        .as_deref()
        != Some(owner.as_str())
    {
        return Err(at(Stage::ConfirmOwner)(Unavailable));
    }
    Ok(())
}
async fn ensure(broker: &impl Broker) -> Result<(), ActivationError> {
    ensure_detailed(broker)
        .await
        .map_err(|failure| failure.kind)
}
async fn owned_detailed(
    connection: Connection,
    broker: &impl Broker,
    cancel: CancellationToken,
) -> Result<(), ActivationFailure> {
    let result = tokio::select! { biased;
        _ = cancel.cancelled() => Err(ActivationFailure::new(ActivationStage::Cancelled, ActivationError::Cancelled)),
        result = ensure_detailed(broker) => result,
    };
    let closed = connection.close().await;
    if closed.is_err() && result.is_ok() {
        Err(ActivationFailure::new(
            ActivationStage::Close,
            ActivationError::Unavailable,
        ))
    } else {
        result
    }
}
/// Call only for explicit application launch/reconnect. Afterwards use the passive
/// NativeClient handshake; accepted activation is not readiness or transfer replay.
pub async fn activate_daemon(
    stream: UnixStream,
    cancel: CancellationToken,
) -> Result<(), ActivationError> {
    activate_daemon_detailed(stream, cancel)
        .await
        .map_err(|failure| failure.kind)
}
pub async fn activate_desktop(
    stream: UnixStream,
    cancel: CancellationToken,
) -> Result<(), ActivationError> {
    activate_desktop_detailed(stream, cancel)
        .await
        .map_err(|failure| failure.kind)
}
pub async fn activate_daemon_detailed(
    stream: UnixStream,
    cancel: CancellationToken,
) -> Result<(), ActivationFailure> {
    activate(stream, cancel, SERVICE).await
}
pub async fn activate_desktop_detailed(
    stream: UnixStream,
    cancel: CancellationToken,
) -> Result<(), ActivationFailure> {
    activate(stream, cancel, super::client::desktop::SERVICE).await
}
pub(crate) async fn ensure_desktop(connection: &Connection) -> Result<(), ActivationError> {
    ensure(&Bus {
        connection,
        target: super::client::desktop::SERVICE,
    })
    .await
}
async fn activate(
    stream: UnixStream,
    cancel: CancellationToken,
    target: &'static str,
) -> Result<(), ActivationFailure> {
    let connection = tokio::select! { biased;
        _ = cancel.cancelled() => return Err(ActivationFailure::new(ActivationStage::Connect, ActivationError::Cancelled)),
        result = connection_builder(stream).build() => result.map_err(|_| ActivationFailure::new(ActivationStage::Connect, ActivationError::Unavailable))?,
    };
    let broker_connection = connection.clone();
    owned_detailed(
        connection,
        &Bus {
            connection: &broker_connection,
            target,
        },
        cancel,
    )
    .await
}
#[cfg(test)]
mod tests;
