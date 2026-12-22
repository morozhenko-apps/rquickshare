//! Owned KDE tray registration. Coordinates are presentation hints only.

use std::io::Cursor;

use futures::StreamExt;
use rqs_lib::service::process::BusAddress;
use tokio::sync::mpsc;
use tokio::sync::watch;
use tokio::task::JoinHandle;
use tokio_util::sync::CancellationToken;
use zbus::{fdo, message::Header, Connection};

const WATCHER: &str = "org.kde.StatusNotifierWatcher";
const PATH: &str = "/StatusNotifierItem";
pub const ICON_NAME: &str = "rquickshare";
type Pixmaps = Vec<(i32, i32, Vec<u8>)>;
type ToolTip<'a> = (&'a str, Pixmaps, &'a str, &'a str);
pub mod menu;

fn icon_pixmap(bytes: &'static [u8]) -> zbus::Result<(i32, i32, Vec<u8>)> {
    let pixbuf = gdk_pixbuf::Pixbuf::from_read(Cursor::new(bytes))
        .map_err(|_| zbus::Error::Failure("Tray icon asset is invalid".into()))?;
    if !pixbuf.has_alpha() || pixbuf.n_channels() != 4 || pixbuf.bits_per_sample() != 8 {
        return Err(zbus::Error::Failure(
            "Tray icon asset has an unsupported pixel format".into(),
        ));
    }
    let width = pixbuf.width() as usize;
    let height = pixbuf.height() as usize;
    let rowstride = pixbuf.rowstride() as usize;
    let pixels = pixbuf.read_pixel_bytes();
    let pixels = pixels.as_ref();
    let mut argb = Vec::with_capacity(width * height * 4);
    for row in 0..height {
        let start = row * rowstride;
        let end = start + width * 4;
        let Some(source_row) = pixels.get(start..end) else {
            return Err(zbus::Error::Failure(
                "Tray icon asset has incomplete pixel data".into(),
            ));
        };
        for rgba in source_row.as_chunks::<4>().0 {
            // StatusNotifierItem transfers ARGB32 bytes in network byte order.
            argb.extend_from_slice(&[rgba[3], rgba[0], rgba[1], rgba[2]]);
        }
    }
    Ok((width as i32, height as i32, argb))
}

fn icon_pixmaps() -> zbus::Result<Pixmaps> {
    let assets: [&'static [u8]; 3] = [
        &include_bytes!("../assets/icons/32x32.png")[..],
        &include_bytes!("../assets/icons/128x128.png")[..],
        &include_bytes!("../assets/icons/128x128@2x.png")[..],
    ];
    assets.into_iter().map(icon_pixmap).collect()
}
async fn authenticate(connection: &Connection, header: &Header<'_>) -> fdo::Result<()> {
    authenticate_uid(connection, header, rustix::process::geteuid().as_raw()).await
}
async fn authenticate_uid(
    connection: &Connection,
    header: &Header<'_>,
    expected: u32,
) -> fdo::Result<()> {
    if header.unix_fds().unwrap_or(0) != 0 {
        return Err(fdo::Error::InvalidArgs(
            "Menu descriptors are forbidden".into(),
        ));
    }
    let sender = header
        .sender()
        .ok_or_else(|| fdo::Error::AccessDenied("Missing sender".into()))?;
    if !sender.as_str().starts_with(':') {
        return Err(fdo::Error::AccessDenied("Invalid sender".into()));
    }
    let uid = fdo::DBusProxy::new(connection)
        .await?
        .get_connection_unix_user(sender.clone().into())
        .await?;
    if !same_user(uid, expected) {
        return Err(fdo::Error::AccessDenied("Different user".into()));
    }
    Ok(())
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct TrayState {
    pub activation: Option<(i32, i32)>,
    pub failed: bool,
    pub context: bool,
}

struct Item {
    updates: watch::Sender<TrayState>,
    icon_pixmaps: Pixmaps,
}
impl Item {
    async fn activate_checked(
        &self,
        x: i32,
        y: i32,
        context: bool,
        connection: &Connection,
        header: Header<'_>,
    ) -> fdo::Result<()> {
        authenticate(connection, &header).await?;
        self.updates.send_modify(|state| {
            if !state.failed {
                state.activation = Some((x, y));
                state.context = context;
            }
        });
        Ok(())
    }
}

fn same_user(actual: u32, expected: u32) -> bool {
    actual == expected
}

#[zbus::interface(name = "org.kde.StatusNotifierItem", spawn = false)]
impl Item {
    async fn activate(
        &self,
        x: i32,
        y: i32,
        #[zbus(connection)] connection: &Connection,
        #[zbus(header)] header: Header<'_>,
    ) -> fdo::Result<()> {
        self.activate_checked(x, y, false, connection, header).await
    }
    async fn secondary_activate(
        &self,
        x: i32,
        y: i32,
        #[zbus(connection)] connection: &Connection,
        #[zbus(header)] header: Header<'_>,
    ) -> fdo::Result<()> {
        self.activate_checked(x, y, false, connection, header).await
    }
    async fn context_menu(
        &self,
        x: i32,
        y: i32,
        #[zbus(connection)] connection: &Connection,
        #[zbus(header)] header: Header<'_>,
    ) -> fdo::Result<()> {
        self.activate_checked(x, y, true, connection, header).await
    }
    #[zbus(property)]
    fn category(&self) -> &str {
        "Communications"
    }
    #[zbus(property)]
    fn id(&self) -> &str {
        "rquickshare"
    }
    #[zbus(property)]
    fn title(&self) -> &str {
        "rQuickShare Native"
    }
    #[zbus(property)]
    fn status(&self) -> &str {
        "Active"
    }
    #[zbus(property)]
    fn icon_name(&self) -> &str {
        // Use bundled pixmaps so a stale theme icon cannot override the product mark.
        ""
    }
    #[zbus(property)]
    fn icon_pixmap(&self) -> Pixmaps {
        self.icon_pixmaps.clone()
    }
    #[zbus(property)]
    fn item_is_menu(&self) -> bool {
        false
    }
    #[zbus(property)]
    fn menu(&self) -> zbus::zvariant::ObjectPath<'static> {
        zbus::zvariant::ObjectPath::try_from(menu::PATH).expect("fixed menu path")
    }
    #[zbus(property)]
    fn tool_tip(&self) -> ToolTip<'_> {
        (
            "",
            self.icon_pixmaps.clone(),
            "rQuickShare Native",
            crate::i18n::label("Send and receive nearby files"),
        )
    }
}

pub struct Tray {
    stop: CancellationToken,
    task: Option<JoinHandle<zbus::Result<()>>>,
    pub updates: watch::Receiver<TrayState>,
    pub menu: menu::Handle,
    commands: Option<mpsc::Receiver<Vec<menu::Action>>>,
}
impl Tray {
    #[cfg(test)]
    pub async fn connect(address: &BusAddress) -> zbus::Result<Self> {
        Self::connect_inner(address, CancellationToken::new(), false).await
    }
    pub async fn connect_when_ready(
        address: &BusAddress,
        cancel: CancellationToken,
    ) -> zbus::Result<Self> {
        Self::connect_inner(address, cancel, true).await
    }
    async fn connect_inner(
        address: &BusAddress,
        cancel: CancellationToken,
        wait: bool,
    ) -> zbus::Result<Self> {
        let stream = address
            .connect()
            .await
            .map_err(|_| zbus::Error::Failure("Tray bus unavailable".into()))?;
        let (updates, receiver) = watch::channel(TrayState::default());
        let (menu_state, mut menu_updates) = watch::channel(menu::State::default());
        let (actions, commands) = mpsc::channel(8);
        let icon_pixmaps = icon_pixmaps()?;
        let connection = rqs_lib::service::bus::connection_builder(stream)
            .serve_at(
                PATH,
                Item {
                    updates: updates.clone(),
                    icon_pixmaps,
                },
            )?
            .serve_at(
                menu::PATH,
                menu::Menu {
                    state: menu_state.clone(),
                    actions,
                    uid: rustix::process::geteuid().as_raw(),
                },
            )?
            .build()
            .await?;
        let setup = async {
            let broker = fdo::DBusProxy::new(&connection).await?;
            // Subscribe before resolving/registering; the owner is pinned until restart.
            let mut changes = broker
                .receive_name_owner_changed_with_args(&[(0, WATCHER)])
                .await?;
            let owner = loop {
                match broker.get_name_owner(WATCHER.try_into()?).await {
                    Ok(owner) => break owner,
                    Err(fdo::Error::NameHasNoOwner(_)) if wait => {
                        let change = changes.next().await.ok_or_else(|| {
                            zbus::Error::Failure("Tray readiness connection closed".into())
                        })?;
                        if change
                            .message()
                            .header()
                            .sender()
                            .is_none_or(|sender| sender.as_str() != "org.freedesktop.DBus")
                        {
                            return Err(zbus::Error::Failure(
                                "Invalid tray readiness sender".into(),
                            ));
                        }
                        let _ = change.args()?;
                    }
                    Err(error) => return Err(error.into()),
                }
            };
            if !same_user(
                broker
                    .get_connection_unix_user(owner.clone().into())
                    .await?,
                rustix::process::geteuid().as_raw(),
            ) {
                return Err(zbus::Error::Failure(
                    "Tray watcher belongs to another user".into(),
                ));
            }
            let watcher = zbus::Proxy::new(
                &connection,
                owner.as_str(),
                "/StatusNotifierWatcher",
                WATCHER,
            )
            .await?;
            watcher
                .call::<_, _, ()>(
                    "RegisterStatusNotifierItem",
                    &connection
                        .unique_name()
                        .ok_or_else(|| zbus::Error::Failure("Missing tray identity".into()))?
                        .as_str(),
                )
                .await?;
            if broker.get_name_owner(WATCHER.try_into()?).await? != owner {
                return Err(zbus::Error::Failure("Tray watcher changed".into()));
            }
            Ok(changes)
        };
        let setup = tokio::select! { biased;
            _ = cancel.cancelled() => Err(zbus::Error::Failure("Tray startup cancelled".into())),
            result = setup => result,
        };
        let mut changes = match setup {
            Ok(changes) => changes,
            Err(error) => {
                let _ = connection.close().await;
                return Err(error);
            }
        };
        let stop = CancellationToken::new();
        let task_stop = stop.clone();
        let task = tokio::spawn(async move {
            let outcome = loop {
                tokio::select! {
                    _ = task_stop.cancelled() => break Ok(()),
                    _ = changes.next() => { updates.send_modify(|state| state.failed = true); break Ok(()); }
                    changed = menu_updates.changed() => {
                        if changed.is_err() { break Ok(()); }
                        let state = *menu_updates.borrow_and_update();
                        if state.exhausted { updates.send_modify(|state| state.failed = true); break Err(zbus::Error::Failure("Menu revision exhausted".into())); }
                        let emitter = zbus::object_server::SignalEmitter::new(&connection, menu::PATH)?;
                        let emitted = tokio::select! { biased; _ = task_stop.cancelled() => break Ok(()), result = menu::Menu::layout_updated(&emitter, state.revision, 0) => result };
                        if let Err(error) = emitted { updates.send_modify(|state| state.failed = true); break Err(error); }
                    }
                }
            };
            drop(changes);
            // Disconnecting the registered unique name unregisters the item.
            outcome.and(connection.close().await)
        });
        Ok(Self {
            stop,
            task: Some(task),
            updates: receiver,
            menu: menu::Handle { state: menu_state },
            commands: Some(commands),
        })
    }
    pub fn take_commands(&mut self) -> Option<mpsc::Receiver<Vec<menu::Action>>> {
        self.commands.take()
    }
    pub async fn close(mut self) -> zbus::Result<()> {
        self.stop.cancel();
        self.task
            .take()
            .expect("owned tray task")
            .await
            .map_err(|_| zbus::Error::Failure("Tray task failed".into()))?
    }
}

impl Drop for Tray {
    fn drop(&mut self) {
        self.stop.cancel();
    }
}

#[cfg(test)]
mod tests;
