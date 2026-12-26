//! Per-user local transport: private directory + atomic request/response files.
//! No socket or pipe is bound; no remote endpoint exists.

use super::{
    proto::{valid_request_id, validate_command_args, Request, Response},
    validate_session_name, CmdError, WakeHandle, MAX_TIMEOUT_MS, MIN_TIMEOUT_MS,
};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        mpsc::{self, Receiver, SyncSender, TrySendError},
        Arc,
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const MAX_REQUEST_BYTES: u64 = 4096;
const MAX_RESPONSE_BYTES: u64 = 256 * 1024;
const LOCK_FILE: &str = "server.lock";
const REQUEST_QUEUE: usize = 16;

static TEMP_SEQ: AtomicU64 = AtomicU64::new(0);

pub(crate) fn unix_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ClientErrorKind {
    Timeout,
    Io,
    Protocol,
}

#[derive(Clone, Debug)]
pub(crate) struct ClientError {
    pub kind: ClientErrorKind,
}

impl ClientError {
    fn io(_detail: impl Into<String>) -> Self {
        Self {
            kind: ClientErrorKind::Io,
        }
    }
    fn protocol(_detail: impl Into<String>) -> Self {
        Self {
            kind: ClientErrorKind::Protocol,
        }
    }
    fn timeout() -> Self {
        Self {
            kind: ClientErrorKind::Timeout,
        }
    }
}

pub(crate) struct GuiRequest {
    pub command: String,
    pub args: Vec<String>,
    pub expires_at_ms: u64,
    pub reply: SyncSender<Response>,
    pub ack: Receiver<()>,
}

pub(crate) struct Server {
    dir: PathBuf,
    stop: Arc<AtomicBool>,
    join: Option<JoinHandle<()>>,
    _lock: File,
}

impl Server {
    pub(crate) fn dir(&self) -> &Path {
        &self.dir
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(join) = self.join.take() {
            let _ = join.join();
        }
    }
}

#[cfg(windows)]
pub(crate) fn local_base_dir() -> io::Result<PathBuf> {
    let root = std::env::var_os("LOCALAPPDATA")
        .filter(|v| !v.is_empty())
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "LOCALAPPDATA is not set"))?;
    Ok(PathBuf::from(root).join("TouchWeave").join("diagnostics"))
}

#[cfg(unix)]
pub(crate) fn local_base_dir() -> io::Result<PathBuf> {
    if let Some(root) = std::env::var_os("XDG_RUNTIME_DIR").filter(|v| !v.is_empty()) {
        return Ok(PathBuf::from(root).join("touchweave-diagnostics"));
    }
    let home = std::env::var_os("HOME")
        .filter(|v| !v.is_empty())
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "HOME is not set"))?;
    Ok(PathBuf::from(home)
        .join(".local")
        .join("state")
        .join("touchweave")
        .join("diagnostics"))
}

#[cfg(not(any(windows, unix)))]
pub(crate) fn local_base_dir() -> io::Result<PathBuf> {
    Err(io::Error::new(
        io::ErrorKind::Unsupported,
        "diagnostics endpoint is unsupported on this platform",
    ))
}

#[cfg(unix)]
fn current_uid() -> u32 {
    unsafe extern "C" {
        fn getuid() -> u32;
    }
    unsafe { getuid() }
}

pub(crate) fn ensure_private_dir(path: &Path) -> io::Result<()> {
    fs::create_dir_all(path)?;
    let meta = fs::symlink_metadata(path)?;
    if meta.file_type().is_symlink() || !meta.is_dir() {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "diagnostics path is not a private directory",
        ));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        if meta.uid() != current_uid() {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "diagnostics directory is not owned by the current user",
            ));
        }
        fs::set_permissions(path, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

fn session_dir(base: &Path, session: &str) -> PathBuf {
    base.join(format!("s-{session}"))
}

fn prepare_session_dir(base: &Path, session: &str) -> io::Result<PathBuf> {
    ensure_private_dir(base)?;
    let dir = session_dir(base, session);
    ensure_private_dir(&dir)?;
    Ok(dir)
}

fn cleanup_transient(dir: &Path) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        if name.starts_with("req-") || name.starts_with("resp-") || name.starts_with("tmp-") {
            let path = entry.path();
            if let Ok(meta) = fs::symlink_metadata(&path) {
                if meta.file_type().is_file() || meta.file_type().is_symlink() {
                    let _ = fs::remove_file(path);
                }
            }
        }
    }
}

fn prune_stale(dir: &Path, max_age: Duration) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        if !(name.starts_with("resp-") || name.starts_with("tmp-")) {
            continue;
        }
        let path = entry.path();
        if let Ok(meta) = fs::symlink_metadata(&path) {
            if meta.is_file() {
                if let Ok(modified) = meta.modified() {
                    if modified.elapsed().is_ok_and(|age| age > max_age) {
                        let _ = fs::remove_file(path);
                    }
                }
            }
        }
    }
}

fn acquire_lock(dir: &Path) -> Result<File, String> {
    let path = dir.join(LOCK_FILE);
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(&path)
        .map_err(|e| format!("cannot open diagnostics lock: {e}"))?;
    match file.try_lock() {
        Ok(()) => Ok(file),
        Err(_) => Err("diagnostics session is already active".into()),
    }
}

fn temp_name(prefix: &str) -> String {
    format!(
        "tmp-{prefix}-{}-{:x}-{}.part",
        std::process::id(),
        unix_ms(),
        TEMP_SEQ.fetch_add(1, Ordering::Relaxed)
    )
}

fn write_atomic(dir: &Path, name: &str, bytes: &[u8]) -> io::Result<()> {
    let tmp = dir.join(temp_name("write"));
    let mut file = OpenOptions::new().write(true).create_new(true).open(&tmp)?;
    if let Err(e) = file.write_all(bytes).and_then(|_| file.flush()) {
        drop(file);
        let _ = fs::remove_file(&tmp);
        return Err(e);
    }
    drop(file);
    let target = dir.join(name);
    if let Err(e) = fs::rename(&tmp, &target) {
        let _ = fs::remove_file(&tmp);
        return Err(e);
    }
    Ok(())
}

fn write_response(dir: &Path, id: &str, response: &Response) {
    if !valid_request_id(id) {
        return;
    }
    let name = format!("resp-{id}.json");
    let _ = write_atomic(dir, &name, response.to_line().as_bytes());
}

fn request_entries(dir: &Path) -> Vec<(String, PathBuf)> {
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut found = Vec::new();
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        let Some(id) = name
            .strip_prefix("req-")
            .and_then(|s| s.strip_suffix(".json"))
        else {
            continue;
        };
        if !valid_request_id(id) {
            continue;
        }
        let path = entry.path();
        if fs::symlink_metadata(&path).is_ok_and(|m| m.is_file()) {
            found.push((id.to_owned(), path));
        }
    }
    found.sort_by(|a, b| a.0.cmp(&b.0));
    found
}

fn handle_request_file(
    session: &str,
    dir: &Path,
    id: &str,
    path: &Path,
    tx: &SyncSender<GuiRequest>,
    wake: &WakeHandle,
) {
    let Ok(meta) = fs::symlink_metadata(path) else {
        return;
    };
    if !meta.is_file() || meta.len() > MAX_REQUEST_BYTES {
        let _ = fs::remove_file(path);
        return;
    }
    let Ok(text) = fs::read_to_string(path) else {
        let _ = fs::remove_file(path);
        return;
    };
    let _ = fs::remove_file(path);
    let Ok(request) = Request::parse(&text) else {
        return;
    };
    if request.id != id || request.session != session {
        return;
    }
    if request.expires_at_ms < unix_ms() {
        return;
    }
    if let Err(error) = validate_command_args(&request.command, &request.args) {
        write_response(
            dir,
            id,
            &Response::failure(&request.command, session, &error),
        );
        return;
    }
    let (reply_tx, reply_rx) = mpsc::sync_channel::<Response>(1);
    let (ack_tx, ack_rx) = mpsc::channel::<()>();
    let wire = GuiRequest {
        command: request.command.clone(),
        args: request.args.clone(),
        expires_at_ms: request.expires_at_ms,
        reply: reply_tx,
        ack: ack_rx,
    };
    match tx.try_send(wire) {
        Ok(()) => wake.wake(),
        Err(TrySendError::Full(_)) => {
            let error = CmdError::new("busy", "diagnostics queue is full");
            write_response(
                dir,
                id,
                &Response::failure(&request.command, session, &error),
            );
            return;
        }
        Err(TrySendError::Disconnected(_)) => return,
    }
    let now = unix_ms();
    if request.expires_at_ms <= now {
        return;
    }
    let remaining = Duration::from_millis(request.expires_at_ms - now);
    match reply_rx.recv_timeout(remaining) {
        Ok(response) => {
            // Keep a tiny grace window for the client's own timeout margin.
            if unix_ms() <= request.expires_at_ms.saturating_add(15) {
                write_response(dir, id, &response);
            }
            let _ = ack_tx.send(());
        }
        Err(_) => {
            // Dropping ack_tx wakes a late close request without blocking it.
        }
    }
}

fn server_loop(
    session: String,
    dir: PathBuf,
    tx: SyncSender<GuiRequest>,
    wake: WakeHandle,
    stop: Arc<AtomicBool>,
) {
    let mut last_prune = Instant::now();
    while !stop.load(Ordering::Acquire) {
        let files = request_entries(&dir);
        let worked = !files.is_empty();
        for (id, path) in files {
            if stop.load(Ordering::Acquire) {
                break;
            }
            handle_request_file(&session, &dir, &id, &path, &tx, &wake);
        }
        if last_prune.elapsed() > Duration::from_secs(30) {
            prune_stale(&dir, Duration::from_secs(120));
            last_prune = Instant::now();
        }
        if !worked {
            thread::sleep(Duration::from_millis(10));
        }
    }
    cleanup_transient(&dir);
}

pub(crate) fn start_server(
    session: &str,
    base: &Path,
    wake: WakeHandle,
) -> Result<(Server, Receiver<GuiRequest>), String> {
    validate_session_name(session).map_err(str::to_owned)?;
    let dir = prepare_session_dir(base, session).map_err(|e| format!("diagnostics dir: {e}"))?;
    let lock = acquire_lock(&dir)?;
    cleanup_transient(&dir);
    let (tx, rx) = mpsc::sync_channel::<GuiRequest>(REQUEST_QUEUE);
    let stop = Arc::new(AtomicBool::new(false));
    let thread_stop = stop.clone();
    let thread_dir = dir.clone();
    let thread_session = session.to_owned();
    let join =
        thread::spawn(move || server_loop(thread_session, thread_dir, tx, wake, thread_stop));
    Ok((
        Server {
            dir,
            stop,
            join: Some(join),
            _lock: lock,
        },
        rx,
    ))
}

fn next_request_id() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0);
    format!(
        "p{}-{:x}-{}",
        std::process::id(),
        nanos,
        TEMP_SEQ.fetch_add(1, Ordering::Relaxed)
    )
}

pub(crate) fn client_request_in(
    base: &Path,
    session: &str,
    command: &str,
    args: &[String],
    timeout: Duration,
) -> Result<Response, ClientError> {
    validate_session_name(session).map_err(|_| ClientError::io("invalid session name"))?;
    let timeout = timeout.min(Duration::from_millis(MAX_TIMEOUT_MS));
    let started = Instant::now();
    let deadline = started + timeout;
    let dir = session_dir(base, session);
    let id = next_request_id();
    let request_name = format!("req-{id}.json");
    let request_path = dir.join(&request_name);
    let response_path = dir.join(format!("resp-{id}.json"));

    // Wait for the GUI endpoint to create its private directory, without
    // creating anything from the client side.
    loop {
        match fs::symlink_metadata(&dir) {
            Ok(meta) => {
                if meta.file_type().is_symlink() || !meta.is_dir() {
                    return Err(ClientError::io("invalid diagnostics endpoint"));
                }
                break;
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) => return Err(ClientError::io(format!("endpoint unavailable: {e}"))),
        }
        let now = Instant::now();
        if now >= deadline {
            return Err(ClientError::timeout());
        }
        thread::sleep(Duration::from_millis(5).min(deadline.saturating_duration_since(now)));
    }

    let now = Instant::now();
    if now >= deadline {
        return Err(ClientError::timeout());
    }
    let remaining_ms = deadline.saturating_duration_since(now).as_millis() as u64;
    let request = Request {
        id: id.clone(),
        session: session.to_owned(),
        command: command.to_owned(),
        args: args.to_vec(),
        expires_at_ms: unix_ms() + remaining_ms.saturating_sub(20).max(1),
    };
    let bytes = request.encode();
    loop {
        match write_atomic(&dir, &request_name, bytes.as_bytes()) {
            Ok(()) => break,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) => return Err(ClientError::io(format!("request write failed: {e}"))),
        }
        let now = Instant::now();
        if now >= deadline {
            return Err(ClientError::timeout());
        }
        thread::sleep(Duration::from_millis(5).min(deadline.saturating_duration_since(now)));
    }

    loop {
        if let Ok(meta) = fs::symlink_metadata(&response_path) {
            if !meta.is_file() || meta.len() > MAX_RESPONSE_BYTES {
                let _ = fs::remove_file(&response_path);
                let _ = fs::remove_file(&request_path);
                return Err(ClientError::protocol("invalid diagnostics response file"));
            }
            let text = match fs::read_to_string(&response_path) {
                Ok(text) => text,
                Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                Err(e) => {
                    let _ = fs::remove_file(&request_path);
                    return Err(ClientError::io(format!("response read failed: {e}")));
                }
            };
            let _ = fs::remove_file(&response_path);
            let response = Response::parse(&text).map_err(ClientError::protocol)?;
            if response.command != command || response.session != session {
                return Err(ClientError::protocol("response does not match request"));
            }
            return Ok(response);
        }
        let now = Instant::now();
        if now >= deadline {
            break;
        }
        thread::sleep(Duration::from_millis(5).min(deadline.saturating_duration_since(now)));
    }
    let _ = fs::remove_file(&request_path);
    let _ = fs::remove_file(&response_path);
    Err(ClientError::timeout())
}

pub(crate) fn request_prod(
    session: &str,
    command: &str,
    args: &[String],
    timeout_ms: u64,
) -> Result<Response, ClientError> {
    let clamped = timeout_ms.clamp(MIN_TIMEOUT_MS, MAX_TIMEOUT_MS);
    let base = local_base_dir().map_err(|e| ClientError::io(format!("diagnostics dir: {e}")))?;
    client_request_in(
        &base,
        session,
        command,
        args,
        Duration::from_millis(clamped),
    )
}
