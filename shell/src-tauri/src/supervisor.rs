//! Engine supervisor.
//!
//! Spawns exactly one child — `uv run earshot-engine run --port 8517` with
//! cwd = `<repo>/engine` — and parses the single stdout hello line
//! `{"event":"hello","port":<u16>,"token":"<str>"}` (see
//! `protocol/earshot.protocol.json` → `handshake.hello`). Once parsed, the
//! `{host, port, token}` triple is injected into every webview as
//! `window.__EARSHOT__` (and re-injected on page loads via
//! [`inject_engine_info_into`]).
//!
//! Attach mode: if `EARSHOT_WS` is set the shell never spawns — it parses the
//! spec (`ws://127.0.0.1:8517?token=dev`, `127.0.0.1:8517`, or just `8517`;
//! token falls back to `EARSHOT_TOKEN` then `"dev"`) and injects that instead.
//! Attached engines are NOT supervised (no restart) — they're yours.
//!
//! Crash policy (design/shell.md §1.5): restart with backoff 0.5s → 2s → 5s →
//! 15s (cap), max 5 consecutive failures, then park: webviews are told via the
//! `earshot:engine-down` event and the engine only comes back when the user
//! picks "Restart engine" in the tray. A hello resets the failure counter.
//! Startup grace for the hello line is 45s (Norton/AV slow-start window).
//!
//! Termination: `uv run` spawns python as a *grandchild*; killing uv alone
//! would orphan the engine, so we kill the tree via `taskkill /T /F`.
//!
//! W1 TODO (not W0): zombie detection (10s socket silence → kill+restart) and
//! humanized error surfacing on the pill.

use std::collections::VecDeque;
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::Duration;

use serde::Deserialize;
use tauri::{AppHandle, Manager};
use tokio::io::{AsyncBufReadExt, BufReader, Lines};
use tokio::process::{Child, ChildStdout, Command};
use tokio::sync::Notify;

const ENGINE_PORT: u16 = 8517; // requested; the hello line is authoritative
const HELLO_TIMEOUT: Duration = Duration::from_secs(45); // AV slow-start grace
const BACKOFF_SECS: [f64; 4] = [0.5, 2.0, 5.0, 15.0];
const MAX_CONSECUTIVE_FAILURES: u32 = 5;
const STDERR_RING_LINES: usize = 200;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// What the webviews need to reach the engine WS.
#[derive(Clone, Debug)]
pub struct EngineInfo {
    pub host: String,
    pub port: u16,
    pub token: String,
    /// true when the shell attached to an externally-run engine (EARSHOT_WS).
    pub attach: bool,
}

/// The engine's one-line stdout handshake.
#[derive(Debug, Deserialize)]
struct HelloLine {
    event: String,
    port: u16,
    token: String,
}

pub struct Supervisor {
    inner: Arc<Inner>,
}

struct Inner {
    app: AppHandle,
    engine: RwLock<Option<EngineInfo>>,
    stderr_ring: Mutex<VecDeque<String>>,
    shutdown: AtomicBool,
    shutdown_notify: Notify,
    restart_notify: Notify,
    child_pid: AtomicU32, // 0 = no live child
}

enum RunOutcome {
    /// Child died (or never said hello). `got_hello` decides failure counting.
    Crashed { got_hello: bool },
    /// Tray asked for a restart — respawn immediately, counter reset.
    ManualRestart,
    Shutdown,
}

impl Supervisor {
    pub fn start(app: AppHandle) -> Self {
        let inner = Arc::new(Inner {
            app,
            engine: RwLock::new(None),
            stderr_ring: Mutex::new(VecDeque::with_capacity(STDERR_RING_LINES)),
            shutdown: AtomicBool::new(false),
            shutdown_notify: Notify::new(),
            restart_notify: Notify::new(),
            child_pid: AtomicU32::new(0),
        });
        let loop_inner = inner.clone();
        tauri::async_runtime::spawn(async move { run_loop(loop_inner).await });
        Self { inner }
    }

    pub fn engine(&self) -> Option<EngineInfo> {
        self.inner.engine.read().expect("engine lock poisoned").clone()
    }

    /// Tray "Restart engine". Also un-parks after 5 consecutive failures.
    pub fn request_restart(&self) {
        self.inner.restart_notify.notify_one();
    }

    /// Last ~200 stderr lines from the engine. Unused until the Doctor tab
    /// (W3) and error toasts (W1) — kept because the ring must be recording
    /// from the very first spawn to be useful.
    #[allow(dead_code)]
    pub fn stderr_tail(&self) -> Vec<String> {
        self.inner
            .stderr_ring
            .lock()
            .expect("stderr ring lock poisoned")
            .iter()
            .cloned()
            .collect()
    }

    /// Called from `RunEvent::Exit` (main thread, sync). Signals the async
    /// loop AND kills the process tree synchronously — we cannot rely on the
    /// async runtime getting scheduled again during teardown.
    pub fn shutdown_blocking(&self) {
        self.inner.shutdown.store(true, Ordering::SeqCst);
        self.inner.shutdown_notify.notify_one();
        let pid = self.inner.child_pid.load(Ordering::SeqCst);
        if pid != 0 {
            kill_tree_blocking(pid);
        }
    }
}

impl Inner {
    fn publish(&self, info: EngineInfo) {
        *self.engine.write().expect("engine lock poisoned") = Some(info);
        self.inject_all();
    }

    fn inject_all(&self) {
        let Some(info) = self.engine.read().expect("engine lock poisoned").clone() else {
            return;
        };
        let script = injection_script(&info);
        for (_label, w) in self.app.webview_windows() {
            let _ = w.eval(&script);
        }
    }

    fn notify_engine_down(&self, parked: bool, failures: u32) {
        let script = format!(
            "window.dispatchEvent(new CustomEvent('earshot:engine-down', {{ detail: {{ parked: {parked}, failures: {failures} }} }}));"
        );
        for (_label, w) in self.app.webview_windows() {
            let _ = w.eval(&script);
        }
    }

    fn push_stderr(&self, line: String) {
        let mut ring = self.stderr_ring.lock().expect("stderr ring lock poisoned");
        if ring.len() >= STDERR_RING_LINES {
            ring.pop_front();
        }
        ring.push_back(line);
    }
}

fn injection_script(info: &EngineInfo) -> String {
    let json = serde_json::json!({
        "host": info.host,
        "port": info.port,
        "token": info.token,
        "attach": info.attach,
    });
    format!(
        "window.__EARSHOT__ = {json}; \
         window.dispatchEvent(new CustomEvent('earshot:engine', {{ detail: window.__EARSHOT__ }}));"
    )
}

/// Re-inject on page load (dev hot reload, manual refresh). No-op until the
/// hello line has been parsed.
pub fn inject_engine_info_into(webview: &tauri::Webview) {
    let Some(sup) = webview.app_handle().try_state::<Supervisor>() else {
        return;
    };
    if let Some(info) = sup.engine() {
        let _ = webview.eval(&injection_script(&info));
    }
}

async fn run_loop(inner: Arc<Inner>) {
    // Attach mode: external engine, no spawning, no supervision.
    if let Ok(spec) = std::env::var("EARSHOT_WS") {
        let env_token = std::env::var("EARSHOT_TOKEN").ok();
        match parse_attach_spec(&spec, env_token.as_deref()) {
            Ok(info) => {
                tracing::info!("attach mode: engine at {}:{} (EARSHOT_WS)", info.host, info.port);
                inner.publish(info);
            }
            Err(e) => {
                tracing::error!("EARSHOT_WS is set but unparseable ({spec:?}): {e}");
                inner.notify_engine_down(true, 0);
            }
        }
        return;
    }

    let mut consecutive_failures: u32 = 0;
    loop {
        if inner.shutdown.load(Ordering::SeqCst) {
            return;
        }
        let got_hello = match run_engine_once(&inner).await {
            RunOutcome::Shutdown => return,
            RunOutcome::ManualRestart => {
                consecutive_failures = 0;
                continue;
            }
            RunOutcome::Crashed { got_hello } => got_hello,
        };
        if got_hello {
            // It ran; this crash starts a fresh failure streak.
            consecutive_failures = 1;
        } else {
            consecutive_failures += 1;
        }

        if consecutive_failures >= MAX_CONSECUTIVE_FAILURES {
            tracing::error!(
                "engine failed {consecutive_failures} times in a row — parking until tray restart"
            );
            inner.notify_engine_down(true, consecutive_failures);
            tokio::select! {
                _ = inner.restart_notify.notified() => {
                    consecutive_failures = 0;
                    continue;
                }
                _ = inner.shutdown_notify.notified() => return,
            }
        }

        let backoff = BACKOFF_SECS[(consecutive_failures as usize - 1).min(BACKOFF_SECS.len() - 1)];
        tracing::warn!(
            "engine down (failure {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}) — respawning in {backoff}s"
        );
        inner.notify_engine_down(false, consecutive_failures);
        tokio::select! {
            _ = tokio::time::sleep(Duration::from_secs_f64(backoff)) => {}
            _ = inner.restart_notify.notified() => { consecutive_failures = 0; }
            _ = inner.shutdown_notify.notified() => return,
        }
    }
}

async fn run_engine_once(inner: &Arc<Inner>) -> RunOutcome {
    let Some(engine_dir) = resolve_engine_dir() else {
        tracing::error!(
            "cannot find <repo>/engine (looked up from cwd and the exe path; \
             set EARSHOT_ENGINE_DIR to override)"
        );
        return RunOutcome::Crashed { got_hello: false };
    };

    let mut cmd = Command::new("uv");
    cmd.args(["run", "earshot-engine", "run", "--port", &ENGINE_PORT.to_string()])
        .current_dir(&engine_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true)
        // Unbuffered UTF-8 stdio: Windows python defaults to cp1252 + block
        // buffering, which would corrupt/withhold the hello line.
        .env("PYTHONUNBUFFERED", "1")
        .env("PYTHONIOENCODING", "utf-8");
    // TODO(W1/W2): inject secrets::{PICOVOICE_ACCESS_KEY, ELEVENLABS_API_KEY}
    // from the keyring as env vars here — keys never touch disk or the WS.
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW); // no console flash: windowed app spawning console-subsystem uv/python

    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            tracing::error!("failed to spawn `uv run earshot-engine` in {engine_dir:?}: {e}");
            return RunOutcome::Crashed { got_hello: false };
        }
    };
    let pid = child.id().unwrap_or(0);
    inner.child_pid.store(pid, Ordering::SeqCst);
    tracing::info!("engine spawned (pid {pid}) in {engine_dir:?}");

    // stderr → tracing + ring buffer (surfaced in Doctor/W3).
    if let Some(stderr) = child.stderr.take() {
        let ring_inner = inner.clone();
        tauri::async_runtime::spawn(async move {
            let mut lines = BufReader::new(stderr).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                tracing::info!(target: "earshot::engine", "{line}");
                ring_inner.push_stderr(line);
            }
        });
    }

    let stdout = child.stdout.take().expect("stdout was piped");
    let mut stdout_lines = BufReader::new(stdout).lines();

    // Phase 1: wait for the hello line.
    enum HelloWait {
        Hello(HelloLine),
        Died,
        Timeout,
        Restart,
        Shutdown,
    }
    let waited = tokio::select! {
        r = tokio::time::timeout(HELLO_TIMEOUT, read_hello(&mut stdout_lines)) => match r {
            Ok(Some(h)) => HelloWait::Hello(h),
            Ok(None) => HelloWait::Died, // stdout closed without a hello
            Err(_) => HelloWait::Timeout,
        },
        _ = child.wait() => HelloWait::Died,
        _ = inner.restart_notify.notified() => HelloWait::Restart,
        _ = inner.shutdown_notify.notified() => HelloWait::Shutdown,
    };
    let hello = match waited {
        HelloWait::Hello(h) => h,
        HelloWait::Died => {
            terminate(inner, &mut child).await; // reap/clean stragglers either way
            return RunOutcome::Crashed { got_hello: false };
        }
        HelloWait::Timeout => {
            tracing::error!("engine printed no hello line within {HELLO_TIMEOUT:?} — killing");
            terminate(inner, &mut child).await;
            return RunOutcome::Crashed { got_hello: false };
        }
        HelloWait::Restart => {
            terminate(inner, &mut child).await;
            return RunOutcome::ManualRestart;
        }
        HelloWait::Shutdown => {
            terminate(inner, &mut child).await;
            return RunOutcome::Shutdown;
        }
    };

    tracing::info!("engine hello: port {}", hello.port);
    inner.publish(EngineInfo {
        host: "127.0.0.1".into(),
        port: hello.port,
        token: hello.token,
        attach: false,
    });

    // Keep draining stdout forever — a full pipe would block the engine.
    tauri::async_runtime::spawn(async move {
        while let Ok(Some(line)) = stdout_lines.next_line().await {
            tracing::info!(target: "earshot::engine", "stdout: {line}");
        }
    });

    // Phase 2: supervise until exit / restart / shutdown.
    tokio::select! {
        status = child.wait() => {
            inner.child_pid.store(0, Ordering::SeqCst);
            tracing::error!("engine exited: {status:?}");
            RunOutcome::Crashed { got_hello: true }
        }
        _ = inner.restart_notify.notified() => {
            tracing::info!("manual engine restart requested");
            terminate(inner, &mut child).await;
            RunOutcome::ManualRestart
        }
        _ = inner.shutdown_notify.notified() => {
            terminate(inner, &mut child).await;
            RunOutcome::Shutdown
        }
    }
}

async fn read_hello(lines: &mut Lines<BufReader<ChildStdout>>) -> Option<HelloLine> {
    while let Ok(Some(line)) = lines.next_line().await {
        if let Some(h) = parse_hello_line(&line) {
            return Some(h);
        }
        // The engine contract is ONE stdout line; tolerate noise but log it.
        tracing::warn!(target: "earshot::engine", "pre-hello stdout noise: {line}");
    }
    None
}

fn parse_hello_line(line: &str) -> Option<HelloLine> {
    let h: HelloLine = serde_json::from_str(line.trim()).ok()?;
    (h.event == "hello" && !h.token.is_empty()).then_some(h)
}

/// `EARSHOT_WS` grammar: `ws://HOST:PORT[/][?token=T]` | `HOST:PORT` | `PORT`.
/// Token precedence: `?token=` > `EARSHOT_TOKEN` env > `"dev"`.
fn parse_attach_spec(spec: &str, env_token: Option<&str>) -> Result<EngineInfo, String> {
    let mut s = spec.trim();
    if s.is_empty() {
        return Err("empty spec".into());
    }
    let mut token: Option<String> = None;
    s = s.strip_prefix("ws://").unwrap_or(s);
    if let Some((head, query)) = s.split_once('?') {
        for pair in query.split('&') {
            if let Some((k, v)) = pair.split_once('=') {
                if k == "token" && !v.is_empty() {
                    token = Some(v.to_string());
                }
            }
        }
        s = head;
    }
    let s = s.trim_end_matches('/');
    let (host, port_str) = match s.rsplit_once(':') {
        Some((h, p)) => (if h.is_empty() { "127.0.0.1" } else { h }, p),
        None => ("127.0.0.1", s),
    };
    let port: u16 = port_str
        .parse()
        .map_err(|_| format!("bad port {port_str:?} in EARSHOT_WS"))?;
    let token = token
        .or_else(|| env_token.map(str::to_string))
        .unwrap_or_else(|| "dev".to_string());
    Ok(EngineInfo { host: host.to_string(), port, token, attach: true })
}

/// Find `<repo>/engine` by walking up from the cwd and the exe dir.
/// `EARSHOT_ENGINE_DIR` overrides (dev convenience + installed layout, W4).
fn resolve_engine_dir() -> Option<PathBuf> {
    if let Some(dir) = std::env::var_os("EARSHOT_ENGINE_DIR") {
        return Some(PathBuf::from(dir));
    }
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            starts.push(dir.to_path_buf());
        }
    }
    for start in starts {
        for dir in start.ancestors() {
            let candidate = dir.join("engine");
            if candidate.join("pyproject.toml").is_file() {
                return Some(candidate);
            }
        }
    }
    None
}

/// Kill the child *tree* and reap it. See module docs for why `taskkill /T`.
async fn terminate(inner: &Arc<Inner>, child: &mut Child) {
    let pid = inner.child_pid.swap(0, Ordering::SeqCst);
    if pid != 0 {
        kill_tree(pid).await;
    }
    match tokio::time::timeout(Duration::from_secs(5), child.wait()).await {
        Ok(_) => {}
        Err(_) => {
            tracing::warn!("engine did not die after taskkill; start_kill fallback");
            let _ = child.start_kill();
            let _ = child.wait().await;
        }
    }
}

#[cfg(windows)]
async fn kill_tree(pid: u32) {
    let mut cmd = Command::new("taskkill");
    cmd.args(["/PID", &pid.to_string(), "/T", "/F"]);
    cmd.creation_flags(CREATE_NO_WINDOW);
    match cmd.status().await {
        Ok(s) if s.success() => {}
        Ok(s) => tracing::warn!("taskkill /T /F pid {pid} exited {s:?}"),
        Err(e) => tracing::warn!("taskkill spawn failed for pid {pid}: {e}"),
    }
}

#[cfg(not(windows))]
async fn kill_tree(_pid: u32) {
    // Non-Windows dev builds only; kill_on_drop / start_kill cover it.
}

#[cfg(windows)]
fn kill_tree_blocking(pid: u32) {
    use std::os::windows::process::CommandExt;
    let _ = std::process::Command::new("taskkill")
        .args(["/PID", &pid.to_string(), "/T", "/F"])
        .creation_flags(CREATE_NO_WINDOW)
        .status();
}

#[cfg(not(windows))]
fn kill_tree_blocking(_pid: u32) {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hello_line_parses() {
        let h = parse_hello_line(r#"{"event":"hello","port":8517,"token":"aabbccdd00112233aabbccdd00112233"}"#)
            .expect("valid hello");
        assert_eq!(h.port, 8517);
        assert_eq!(h.token.len(), 32);
    }

    #[test]
    fn hello_line_tolerates_extra_fields_and_whitespace() {
        let h = parse_hello_line("  {\"event\":\"hello\",\"port\":49321,\"token\":\"dev\",\"pid\":123}  ")
            .expect("valid hello");
        assert_eq!(h.port, 49321);
        assert_eq!(h.token, "dev");
    }

    #[test]
    fn hello_line_rejects_noise() {
        assert!(parse_hello_line("warming up models...").is_none());
        assert!(parse_hello_line(r#"{"event":"state","port":1,"token":"x"}"#).is_none());
        assert!(parse_hello_line(r#"{"event":"hello","port":8517,"token":""}"#).is_none());
        assert!(parse_hello_line("").is_none());
    }

    #[test]
    fn attach_spec_full_url() {
        let i = parse_attach_spec("ws://127.0.0.1:8517/?token=abc123", None).unwrap();
        assert_eq!((i.host.as_str(), i.port, i.token.as_str(), i.attach), ("127.0.0.1", 8517, "abc123", true));
    }

    #[test]
    fn attach_spec_host_port_env_token() {
        let i = parse_attach_spec("localhost:9000", Some("tok")).unwrap();
        assert_eq!((i.host.as_str(), i.port, i.token.as_str()), ("localhost", 9000, "tok"));
    }

    #[test]
    fn attach_spec_bare_port_defaults() {
        let i = parse_attach_spec("8517", None).unwrap();
        assert_eq!((i.host.as_str(), i.port, i.token.as_str()), ("127.0.0.1", 8517, "dev"));
    }

    #[test]
    fn attach_spec_query_token_beats_env() {
        let i = parse_attach_spec("ws://127.0.0.1:8517?token=fromquery", Some("fromenv")).unwrap();
        assert_eq!(i.token, "fromquery");
    }

    #[test]
    fn attach_spec_rejects_garbage() {
        assert!(parse_attach_spec("", None).is_err());
        assert!(parse_attach_spec("ws://127.0.0.1:notaport", None).is_err());
    }
}
